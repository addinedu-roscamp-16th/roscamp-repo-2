#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Pinky 동적 객체 회피 V4.24 · 최종 직진 10cm · 지지대 볼트 필터 내장

팀 인계용 단일 파일. ROS 2 Jazzy / Linux / Python 3.12.
파이썬 프로젝트 파일과 압축 해제 과정이 더 필요하지 않다.
기존 ROS 2, tf2, NumPy, GStreamer 지원 OpenCV, PyTorch, Ultralytics,
학습한 YOLO best.pt 및 로봇 센서 송신 환경은 별도로 준비한다.

독립 실행 예시 (모터 출력 기본 OFF)
    source /opt/ros/jazzy/setup.bash
    source ~/yolo_env/bin/activate
    export ROS_DOMAIN_ID=41 ROS_AUTOMATIC_DISCOVERY_RANGE=SUBNET
    python3 pinky_dynamic_v424_10cm.py --self-test
    AMR_ENABLE_MOTION=0 AMR_SHOW_VIDEO=1 python3 -u pinky_dynamic_v424_10cm.py

AMR_MODEL_PATH 기본값은 ~/pinky_pro/amr/runs/yolo11n_person_amr_cart/weights/best.pt
AMR_CAMERA_PORT 기본값은 4002 (H.264 RTP). 카메라 송신기, /scan, /odom, TF 필요.
내장 노드 lidar_filter가 /scan을 구독하고 /scan_filtered를 발행한다.
외부 필터와 동시 실행하지 않는다. 정면은 LiDAR 원본 기준 180도로 가정한다.
필터 각도와 거리 범위에 해당하는 실제 반사점도 NaN으로 바뀔 수 있다.

관제 연동 참고
    하나의 파일을 역할별 자식 프로세스로 재실행해 영상 처리와 모터 감시를 분리한다.
    AMR_ENABLE_MOTION=1인 실행기만 geometry_msgs/Twist를 /cmd_vel에 발행한다.
    실주행은 도메인 41, 터미널, 기존 속도 발행자 0개, 구독자 1개가 필요하다.
    기존 관제·Nav2·다른 회피 제어기와 동시에 속도를 발행하지 않는다.
    READY 후 구역을 확인하고 Enter 한 번으로 시작한다. 중단은 Ctrl+C 또는 주행 중 Enter.
    기본 AMR_LATE_PERSON=1이면 초기 미검출 상태에서도 전방 확인 후 직진한다.
    시험 전체 15초 / 35cm / 누적 회전 90도. 마지막 직진은 0.05m/s로 0.100m.
    성공은 [V424 RESULT] DONE 및 [V424 STOP] COMPLETED로 확인한다.
    사용자 중단도 종료 코드 0일 수 있다. 관제용 자동 시작·제어권 중재 기능은 별도다.
    원본 V4.24는 단일 인형 시험용이다. 실제 구동 전 바퀴를 띄워 명령 단절 시
    로봇 자체의 자동 정지를 확인한다. 사람이나 반려동물로 시험하지 않는다.
"""
import argparse
import hashlib
import math
import os
from pathlib import Path
import select
import signal
import socket
import subprocess
import sys
import time
from functools import cache
from types import SimpleNamespace

THIS_FILE = Path(__file__).resolve()
# 12-21 pode_dyn_avoid 사본: 토픽 이름은 V424_TOPICS("/odom=/pode1/odom /cmd_vel=...")로 바꾼다.
# remap 인자로는 발행자 · 구독자 수 검사(count_publishers)가 이름을 따라가지 않아 이름 자체를 바꾼다.
_TOPICS = dict(i.split('=', 1) for i in os.environ.get('V424_TOPICS', '').split() if '=' in i)


def T(name):
    return _TOPICS.get(name, name)


SCAN_TOPIC = T('/scan_filtered')
ROLES = ('lidar_filter', 'perception', 'coordinate_transform', 'kalman_tracker',
         'trajectory_predictor', 'collision_predictor', 'planner')

# Each role imports only its dependencies. The supervisor does not load the
# camera, GPU model, planner or ROS message libraries in the dry-run path.


# ── 지지대 볼트 필터 ────────────────────────────────────────
class BoltMask:
    """Uploaded support-bolt windows, in robot degrees and metres."""
    def __init__(self):
        # 왼쪽 볼트 필터 범위 (로봇 기준)
        self.LEFT_ANGLE_MIN = -170.0
        self.LEFT_ANGLE_MAX = -130.0
        self.LEFT_RANGE_MIN = 0.04
        self.LEFT_RANGE_MAX = 0.09

        # 오른쪽 볼트 필터 범위 (로봇 기준)
        self.RIGHT_ANGLE_MIN = 130.0
        self.RIGHT_ANGLE_MAX = 170.0
        self.RIGHT_RANGE_MIN = 0.04
        self.RIGHT_RANGE_MAX = 0.09

    def normalize_angle(self, angle):
        return math.atan2(
            math.sin(angle),
            math.cos(angle)
        )

    def is_bolt(self, angle_deg, distance):

        # 왼쪽 볼트
        left_bolt = (
            self.LEFT_ANGLE_MIN <= angle_deg <= self.LEFT_ANGLE_MAX
            and self.LEFT_RANGE_MIN <= distance <= self.LEFT_RANGE_MAX
        )

        # 오른쪽 볼트
        right_bolt = (
            self.RIGHT_ANGLE_MIN <= angle_deg <= self.RIGHT_ANGLE_MAX
            and self.RIGHT_RANGE_MIN <= distance <= self.RIGHT_RANGE_MAX
        )

        return left_bolt or right_bolt

    def apply(self, msg):
        ranges = list(msg.ranges)

        valid_points = []
        filtered_count = 0

        for i, distance in enumerate(ranges):

            # 유효하지 않은 거리 데이터는 그대로 유지
            if not (
                math.isfinite(distance)
                and msg.range_min <= distance <= msg.range_max
            ):
                continue

            # 원본 라이다 각도
            angle = msg.angle_min + i * msg.angle_increment

            # 로봇 정면 기준 각도로 변환
            robot_angle = self.normalize_angle(
                -(angle + math.pi)
            )

            angle_deg = math.degrees(robot_angle)

            # 볼트 판별
            if self.is_bolt(angle_deg, distance):

                # 해당 포인트를 NaN으로 변경
                ranges[i] = float('nan')
                filtered_count += 1

                continue

            # 볼트가 아닌 유효 장애물 저장
            valid_points.append((robot_angle, distance))

        return ranges, valid_points, filtered_count


def _lidar_filter():
    import copy
    import rclpy
    from rclpy.node import Node
    from rclpy.qos import qos_profile_sensor_data
    from sensor_msgs.msg import LaserScan

    class LidarDistance(Node):
        def __init__(self):
            super().__init__('lidar_filter')
            self.mask = BoltMask()
            self.filtered_publisher = self.create_publisher(
                LaserScan, SCAN_TOPIC, qos_profile_sensor_data)
            self.subscription = self.create_subscription(
                LaserScan, T('/scan'), self.scan_callback, qos_profile_sensor_data)
            self.get_logger().info('[V424 FILTER] /scan -> /scan_filtered | 130..170 deg both sides, 0.04..0.09 m')

        def check_source(self):
            if self.count_publishers(SCAN_TOPIC) > 1:
                raise RuntimeError('duplicate /scan_filtered publisher: stop external lidar_filtered_pub.py')
            if self.count_publishers(T('/scan')) > 1:
                raise RuntimeError('duplicate /scan publisher: isolate the test robot')

        def scan_callback(self, msg):
            self.check_source()
            if not msg.ranges:
                return
            ranges, points, count = self.mask.apply(msg)
            output = copy.deepcopy(msg)
            output.ranges = ranges
            self.filtered_publisher.publish(output)
            if points:
                angle, distance = min(points, key=lambda p: p[1])
                status = f'nearest={distance:.3f} m angle={math.degrees(angle):.1f} deg'
            else:
                status = 'no valid points'
            self.get_logger().info(f'[V424 FILTER] removed={count} {status}', throttle_duration_sec=1.0)

    def main():
        rclpy.init()
        node = LidarDistance()
        try:
            while rclpy.ok():
                rclpy.spin_once(node, timeout_sec=.20)
                node.check_source()
        except KeyboardInterrupt:
            pass
        except rclpy.executors.ExternalShutdownException:
            pass
        finally:
            node.destroy_node()
            if rclpy.ok():
                rclpy.shutdown()

    return SimpleNamespace(main=main, LidarDistance=LidarDistance)


# ── 주행 명령 검증 및 실험 한도 ────────────────────────────────────────
@cache
def _guard424():
    """Fail-closed motion budget for the single-doll crossing trial. SI units."""
    import math
    import struct

    # The final byte describes the interlock. ACQUIRE can only request zero speed.
    NORMAL, READY, ACQUIRE = 0, 1, 2
    PACKET = struct.Struct('!ddddB')
    ACQUIRE_LIMIT = 5.0
    MAX_V = .05
    MAX_W = .35
    LEASE = .18
    TIME_LIMIT = 15.
    DIST_LIMIT = .35
    TURN_LIMIT = math.radians(90)
    ODOM_YAW_LIMIT = math.radians(90)
    ODOM_STOPS = {b'ODOM_YAW':'odom_yaw_limit', b'ODOM_DIST':'odom_distance_limit'}
    PAUSE_LIMIT = 2.0
    STARTUP_LIMIT = 5.0

    class StopTrial(Exception):
        pass

    class Guard:
        def __init__(self, startup_limit=PAUSE_LIMIT):
            if startup_limit not in (PAUSE_LIMIT, STARTUP_LIMIT):
                raise ValueError("invalid startup limit")
            self.startup_limit = startup_limit
            self.startup_done = False
            self.armed = self.last = self.last_motion = None
            self.budget = self.rotation = self.signed_rotation = 0.
            self.cmd = (0.,0.)
            self.packet = None
            self.prompted = False
            self.acquire_since = None
            self.acquire_closed = False

        def check_pause(self, now):
            if not self.startup_done and self.startup_limit > PAUSE_LIMIT:
                if now-self.armed >= self.startup_limit:
                    raise StopTrial("startup preparation >= 5s, restart required")
            elif now-self.last_motion >= PAUSE_LIMIT:
                raise StopTrial("hold >= 2s, restart required")

        def receive(self, blob, now):
            if len(blob) != PACKET.size:
                raise StopTrial('bad packet')
            sent, expiry, v, w, ready = PACKET.unpack(blob)
            if (not all(map(math.isfinite,(sent,expiry,v,w))) or
                    not 0 <= v <= MAX_V or abs(w)>MAX_W or sent>now or
                    expiry>sent+LEASE+.0001 or (self.packet and sent<self.packet[0])):
                raise StopTrial('invalid command or time')
            if ready not in (NORMAL,READY,ACQUIRE) or (ready and (v or w)):
                raise StopTrial('invalid phase or nonzero interlock command')
            if self.armed is not None:
                if self.acquire_since is not None and now-self.acquire_since >= ACQUIRE_LIMIT:
                    raise StopTrial('initial acquisition >= 5s, restart required')
                if ready == ACQUIRE:
                    if self.acquire_closed or sent < self.armed:
                        raise StopTrial('unexpected initial acquisition')
                    if self.acquire_since is None:
                        self.check_pause(now)
                        self.startup_done = True
                        self.acquire_since = sent
                elif self.acquire_since is not None:
                    self.acquire_closed = True
                    self.acquire_since = None
                    self.last_motion = now
            self.packet = sent,expiry,v,w,ready

        def ready(self, now):
            return bool(self.packet and self.packet[4]==READY and now<self.packet[1]
                        and not any(self.packet[2:4]))

        def arm(self, now):
            if self.armed is not None or not self.ready(now):
                raise StopTrial('arm rejected: need current READY')
            self.armed = self.last = self.last_motion = now
            self.packet = None

        def metrics(self):
            elapsed = 0. if self.armed is None else self.last-self.armed
            return (f't={elapsed:.3f} travel_cmd={self.budget:.3f} '
                    f'turn_abs_deg={math.degrees(self.rotation):.2f} '
                    f'turn_net_deg={math.degrees(self.signed_rotation):+.2f}')

        def step(self, now):
            if self.armed is None:
                return (0.,0.)
            dt = now-self.last
            self.last = now
            if not 0<=dt<=LEASE:
                raise StopTrial('supervisor timing')
            self.budget += dt*abs(self.cmd[0])
            self.rotation += dt*abs(self.cmd[1])
            self.signed_rotation += dt*self.cmd[1]
            hits = []
            if now-self.armed >= TIME_LIMIT: hits.append('time_limit')
            if self.budget >= DIST_LIMIT: hits.append('distance_limit')
            if self.rotation >= TURN_LIMIT: hits.append('rotation_limit')
            if hits:
                raise StopTrial('trial limit ' + '+'.join(hits))
            if self.acquire_since is not None:
                if now-self.acquire_since>=ACQUIRE_LIMIT:
                    raise StopTrial('initial acquisition >= 5s, restart required')
            else:
                self.check_pause(now)
            if self.packet is None:
                if now-self.armed>=LEASE:
                    raise StopTrial('no planner heartbeat')
                return (0.,0.)
            sent,expiry,v,w,ready = self.packet
            if now-sent>=LEASE:
                raise StopTrial('planner timeout')
            self.cmd = (v,w) if sent>=self.armed and now<expiry else (0.,0.)
            if any(self.cmd):
                self.startup_done = True
                self.last_motion = now
            return self.cmd

    return SimpleNamespace(**locals())


# ── 실행 및 모터 제어 감시 ────────────────────────────────────────
def main():
    """Start the built-in nodes, enforce one velocity owner, and stop as a group."""
    limits = _guard424()
    Guard, StopTrial, PACKET = limits.Guard, limits.StopTrial, limits.PACKET
    STARTUP_LIMIT, PAUSE_LIMIT = limits.STARTUP_LIMIT, limits.PAUSE_LIMIT
    ODOM_STOPS = limits.ODOM_STOPS
    live = os.getenv('AMR_ENABLE_MOTION','0')=='1'
    late = os.getenv('AMR_LATE_PERSON','1')=='1'
    env=os.environ.copy()
    if late:
        print('[V424 LATE] Enter permits continuous low-speed motion WITHOUT person, within trial limits.',flush=True)
    # 12-21 사본: 도메인 · 디스커버리는 부른 쪽(dyn_switch) 환경을 그대로 쓴다
    if env.get('AMR_SCAN_TOPIC', SCAN_TOPIC) != SCAN_TOPIC:
        print('[V424 STOP] built-in filter requires AMR_SCAN_TOPIC=/scan_filtered')
        return 2
    env['AMR_SCAN_TOPIC'] = SCAN_TOPIC
    env.pop('V424_CHANNEL',None)
    env['AMR_ENABLE_MOTION']='1' if live else '0'
    # 12-21 사본: 시작(Enter)은 dyn_switch가 stdin 파이프로 준다(터미널 · 도메인 41 검사 뺌)
    if live and env['AMR_SCAN_TOPIC']!=SCAN_TOPIC:
        print('[STOP] use '+SCAN_TOPIC)
        return 2
    digest = hashlib.sha256(THIS_FILE.read_bytes()).hexdigest()
    print(f'[V424 SOURCE] {THIS_FILE.name} sha256={digest} final=0.100 m filter=internal', flush=True)
    stopping=False
    def request_stop(*args):
        nonlocal stopping
        stopping=True
    for sig in (signal.SIGTERM,signal.SIGINT,signal.SIGHUP):
        signal.signal(sig, request_stop)
    children=[]
    node=pub=None
    local,peer=socket.socketpair(socket.AF_UNIX,socket.SOCK_DGRAM)
    local.setblocking(False)
    guard=Guard(startup_limit=STARTUP_LIMIT if late else PAUSE_LIMIT)
    rc=0
    reason='user stop'
    try:
        if live:
            import rclpy
            from rclpy.signals import SignalHandlerOptions
            from geometry_msgs.msg import Twist
            rclpy.init(args=ros_args(),signal_handler_options=SignalHandlerOptions.NO)
            node=rclpy.create_node('pinky_v424_supervisor')
            until=time.monotonic()+10.
            stable=None
            while not stopping:
                rclpy.spin_once(node,timeout_sec=.05)
                now=time.monotonic()
                if node.count_publishers(T('/cmd_vel'))>0:
                    raise StopTrial('existing /cmd_vel publisher, close other controller')
                if node.count_publishers(SCAN_TOPIC)>0:
                    raise StopTrial('existing /scan_filtered publisher, stop external filter')
                if node.count_subscribers(T('/cmd_vel'))==1:
                    if stable is None: stable=now
                    if now-stable>=1.0: break
                else: stable=None
                if now>until: raise StopTrial('need exactly one /cmd_vel subscriber')
            if stopping: return 0
            pub=node.create_publisher(Twist,T('/cmd_vel'),1)
            pub.publish(Twist())
        print('[V424 LAUNCH]', 'LIVE waiting for valid inputs and Enter' if live else 'DRY RUN',flush=True)
        for role in ROLES:
            if stopping: break
            childenv=env.copy()
            fds=()
            if role=='planner':
                fds=(peer.fileno(),)
                childenv['V424_CHANNEL']=str(peer.fileno())
            children.append((role,subprocess.Popen(
                [sys.executable, '-u', str(THIS_FILE), '--worker', role],
                env=childenv,pass_fds=fds,
                stdin=subprocess.DEVNULL,start_new_session=True)))
        peer.close()
        begin=time.monotonic()
        last_print=0.
        last_cmd=None
        linked=False
        while not stopping:
            for s,p in children:
                if p.poll() is not None:
                    raise StopTrial(f'child exited {s} rc={p.returncode}')
            if not live:
                time.sleep(.03)
                continue
            rclpy.spin_once(node,timeout_sec=0.)
            now=time.monotonic()
            if (node.count_publishers(T('/cmd_vel'))!=1 or pub.get_subscription_count()!=1 or
                    node.count_subscribers(T('/cmd_vel'))!=1):
                if linked or now-begin>4.: raise StopTrial('cmd_vel graph changed or not connected')
                time.sleep(.02)
                continue
            linked=True
            for topic in (T('/odom'),T('/scan'),T('/scan_filtered'),T('/amr/vision_detections'),
                          T('/human_tracking/measurement_health'),T('/human_tracking/state'),
                          T('/human_tracking/predicted_path'),T('/human_tracking/valid'),
                          T('/human_tracking/prediction_valid'),T('/human_tracking/point'),
                          T('/human_tracking/point_odom')):
                if node.count_publishers(topic)>1:
                    raise StopTrial('duplicate publisher '+topic)
            while True:
                try: data=local.recv(PACKET.size+1)
                except BlockingIOError: break
                if data in ODOM_STOPS:
                    raise StopTrial(ODOM_STOPS[data])
                if data==b'ABORT':
                    raise StopTrial('sensor or safety stop, inspect V424 logs')
                if data==b'DONE':
                    if guard.armed is None or not guard.packet or any(guard.packet[2:4]):
                        raise StopTrial('unexpected completion')
                    reason='COMPLETED 0.100 m odom target'
                    return 0
                guard.receive(data,time.monotonic())
            now=time.monotonic()
            if guard.armed is None:
                if not guard.ready(now) and guard.prompted:
                    guard.prompted=False
                    print('[V424 NOT READY] 입력 상태 변경. 다음 READY까지 대기',flush=True)
                # 12-21 사본: 회피는 언제 올지 몰라 시작 대기 90 s 한도를 뺀다
                if select.select([sys.stdin],[],[],0)[0]:
                    line=sys.stdin.readline()
                    if not line: raise StopTrial('stdin closed')
                    if guard.prompted and line=='\n' and guard.ready(now):
                        guard.arm(now)
                        local.send(b'GO')
                        print('[V424 ARMED] LIVE. Ctrl+C to stop',flush=True)
                        if late:
                            print('[V424 STARTUP WAIT] up to 5s before first motion or acquisition; zero until valid',flush=True)
                    else:
                        print('[WAIT] Enter ignored. Wait for READY.',flush=True)
                        guard.prompted=False
                if guard.armed is None and guard.ready(now) and (not guard.prompted or now-last_print>=2):
                    print('[V424 READY]', '센서 준비 완료. person 유무와 관계없이 Enter로 시작' if late else '정면 인형 확인 후 Enter',flush=True)
                    last_print=now
                    guard.prompted=True
            elif select.select([sys.stdin],[],[],0)[0]:
                raise StopTrial('terminal input during run')
            v,w=guard.step(time.monotonic())
            if stopping: break
            cmd=Twist()
            cmd.linear.x=v
            cmd.angular.z=w
            pub.publish(cmd)
            if guard.armed is not None and ((v,w)!=last_cmd or now-last_print>=.5):
                last_cmd=(v,w)
                last_print=now
                print(f'[V424 CMD] {guard.metrics()} v={v:.3f} w={w:.3f}',flush=True)
            time.sleep(.02)
    except StopTrial as exc:
        reason=str(exc)
        rc=2
    finally:
        if pub is not None:
            for _ in range(8):
                try: pub.publish(Twist())
                except Exception: break
                time.sleep(.025)
        peer.close()
        for sig,delay in [(signal.SIGINT,2.),(signal.SIGTERM,1.),(signal.SIGKILL,.5)]:
            for _,p in children:
                if p.poll() is None:
                    try: os.killpg(p.pid,sig)
                    except ProcessLookupError: pass
            end=time.monotonic()+delay
            while time.monotonic()<end and any(p.poll() is None for _,p in children):
                time.sleep(.025)
        local.close()
        if node is not None:
            node.destroy_node()
            if rclpy.ok(): rclpy.shutdown()
        if guard.armed is not None:
            print('[V424 BUDGET]',guard.metrics(),flush=True)
        print('[V424 STOP]',reason,flush=True)
    return rc


# ── 카메라-LiDAR 관측 대응 ────────────────────────────────────────
@cache
def _association_core_v415():
    import os
    import math
    import time
    import threading

    from rclpy.node import Node
    from std_msgs.msg import Bool
    from nav_msgs.msg import Odometry
    from rclpy.time import Time
    from tf2_ros import Buffer, TransformListener, TransformException
    from tf2_geometry_msgs import do_transform_point
    from sensor_msgs.msg import LaserScan
    from geometry_msgs.msg import PointStamped
    from rclpy.qos import QoSProfile, ReliabilityPolicy, HistoryPolicy
    from rclpy.executors import SingleThreadedExecutor, ExternalShutdownException


    # ==========================================
    # 3. 설정
    # ==========================================

    CAMERA_HFOV_DEG = 62.0
    # 카메라가 실제로 보는 전방 영역만 LiDAR 후보로 사용
    CAMERA_HALF_FOV_DEG = CAMERA_HFOV_DEG / 2.0

    # LiDAR 군집화 설정
    CLUSTER_DISTANCE_THRESHOLD = 0.15  # 인접 포인트 간 거리 차이(m)
    CLUSTER_MIN_POINTS = 2
    CLUSTER_MAX_GAP_DEG = 1.5          # 군집 내 인접 측정점의 최대 각도 간격

    # YOLO와 LiDAR 장애물 방향 매칭 시 Bounding Box 바깥 허용 각도
    YOLO_MATCH_MARGIN_DEG = 3.0

    # 객체 군집 거리 병합 허용 범위
    PERSON_DEPTH_MARGIN = 0.05
    LIDAR_HOLD = 0.5
    EXTENDED_HOLD = 3.0
    SIDE_FOV = 100.0
    MATCH_RADIUS = 0.05
    AMBIGUITY_MARGIN = 0.015
    SEED_BOX_TOL_M = 0.15   # 12-22 사본: 처음 잡을 때 상자 라이다 거리와 덩어리 거리 차 허용
    SEED_WIDE_DEG = 10.0    # 12-22 사본: 처음 잡을 때 상자 좌우 바깥 허용 각도(원래 YOLO_MATCH_MARGIN_DEG 3°)


    def extension_confidence(points, error, continuous, separation):
        """Sparse returns require tighter residual and greater candidate separation."""
        if points >= 6:
            limit, margin = .025, .015
        elif points >= 4:
            limit, margin = .012, .020
        elif points >= 2:
            limit, margin = .006, .025
        else:
            return False, 0.0, 0.0
        return continuous and error <= limit and separation >= margin, limit, margin


    def normalize_angle(angle):
        """각도를 [-pi, pi] 범위로 정규화."""
        return math.atan2(math.sin(angle), math.cos(angle))


    def robot_to_lidar_angle(robot_angle):
        """
        로봇 기준 각도 -> LiDAR 원본 각도.
        """
        return normalize_angle(-robot_angle - math.pi)


    def lidar_to_robot_angle(lidar_angle):
        """LiDAR 원본 각도 -> 로봇 기준 각도.
        전방 0도, 오른쪽(시계 방향) 양수, 왼쪽 음수.
        """
        return normalize_angle(-(lidar_angle + math.pi))


    def camera_x_to_angle(x_pixel, image_width):
        """영상의 x 픽셀 위치를 카메라 중심 기준 각도로 변환."""
        normalized_x = (2.0 * x_pixel / image_width) - 1.0
        return math.degrees(
            math.atan(
                normalized_x * math.tan(math.radians(CAMERA_HFOV_DEG / 2.0))
            )
        )


    class AssociationCore(Node):
        def __init__(self):
            super().__init__('human_tracking')
            self.data_lock = threading.Lock()
            self.scan_data = None
            self.last_scan_time = 0.0
            self.last_stamp = None
            self.last_detection_time = None
            self.valid = False
            self.last_fusion = None
            self.last_match_stamp = None
            self.strong_matches = 0
            self.seed = None
            self.challenger = None
            self.reselect_pending = False
            self.kf_state = None
            self.kf_valid = False
            self.kf_valid_time = 0.0
            self.mode = 'TRACK_LOST'
            self.counts = dict(fusion=0, missing=0, lidar=0, failed=0, reacquired=0, gate_reject=0, seed_wait=0, seed_tf_fail=0, seed_reset=0, quality_reject=0, reselect=0)
            self.tf_buffer = Buffer()
            self.tf_listener = TransformListener(self.tf_buffer, self)
            self.state_sub = self.create_subscription(Odometry, T('/human_tracking/state'), self.state_callback, 10)
            self.valid_sub = self.create_subscription(Bool, T('/human_tracking/valid'), self.valid_callback, 10)
            self.stats_timer = self.create_timer(5.0, self.print_statistics)
            self.scan_sub = self.create_subscription(
                LaserScan, os.getenv('AMR_SCAN_TOPIC', T('/scan')), self.scan_callback,
                QoSProfile(depth=1, reliability=ReliabilityPolicy.BEST_EFFORT,
                           history=HistoryPolicy.KEEP_LAST))
            self.point_pub = self.create_publisher(PointStamped, T('/human_tracking/point'), 10)
            self.get_logger().info('Human tracking V4.15 started (NO MOTOR CONTROL)')

        def state_callback(self, msg):
            with self.data_lock:
                self.kf_state = msg

        def valid_callback(self, msg):
            with self.data_lock:
                self.kf_valid = msg.data
                self.kf_valid_time = time.monotonic()
                if not msg.data:
                    self.kf_state = None

        def print_statistics(self):
            with self.data_lock:
                counts = self.counts.copy()
            self.get_logger().info('[V4.15 STATS] ' + ' | '.join(f'{k}={v}' for k,v in counts.items()))

        def increment(self, key):
            with self.data_lock:
                self.counts[key] += 1

        @staticmethod
        def centroid(cluster):
            return tuple(sum(p['distance'] * f(p['raw_angle']) for p in cluster)/len(cluster) for f in (math.cos, math.sin))

        def lookup_bounded(self, target, source, stamp):
            # Called only from perception worker, never the ROS executor.
            deadline = time.monotonic() + .04
            while True:
                try:
                    return self.tf_buffer.lookup_transform(target, source, stamp)
                except TransformException:
                    if time.monotonic() >= deadline or (self.get_clock().now()-stamp).nanoseconds/1e9 >= .45:
                        raise
                    time.sleep(.005)

        def predicted_target(self, scan, limit=CAMERA_HALF_FOV_DEG):
            now = time.monotonic()
            with self.data_lock:
                state = self.kf_state
                kf_valid = self.kf_valid
                kf_valid_time = self.kf_valid_time
            if state is None or not kf_valid or now-kf_valid_time > 0.3:
                return None
            if state.header.frame_id != 'odom' or state.child_frame_id != 'tracked_person':
                return None
            stamp = Time.from_msg(scan.header.stamp)
            st = Time.from_msg(state.header.stamp)
            dt = (stamp-st).nanoseconds/1e9
            age = (self.get_clock().now()-st).nanoseconds/1e9
            if not (0 <= dt <= 0.5 and 0 <= age <= 0.5):
                return None
            pos = state.pose.pose.position
            vel = state.twist.twist.linear
            if not all(map(math.isfinite, (pos.x,pos.y,vel.x,vel.y))):
                return None
            predicted = PointStamped()
            predicted.header.frame_id = 'odom'
            predicted.header.stamp = scan.header.stamp
            predicted.point.x = pos.x + vel.x*dt
            predicted.point.y = pos.y + vel.y*dt
            try:
                tf = self.lookup_bounded(scan.header.frame_id, 'odom', stamp)
                target = do_transform_point(predicted, tf).point
            except TransformException as exc:
                self.get_logger().warn(f'[MATCH TF FAIL] {exc}', throttle_duration_sec=1.0)
                return None
            if not all(map(math.isfinite,(target.x,target.y))):
                return None
            if abs(math.degrees(lidar_to_robot_angle(math.atan2(target.y,target.x)))) > limit:
                return None
            return target

        def fallback_cluster(self, scan, clusters, detections):
            now = time.monotonic()
            def reject(reason):
                self.get_logger().warn(f'[FALLBACK REJECT] {reason}', throttle_duration_sec=.2)
                return None
            if self.last_fusion is None or now-self.last_fusion > EXTENDED_HOLD:
                return reject('fusion hold expired or absent')
            target = self.predicted_target(scan, SIDE_FOV)
            if target is None:
                return reject('KF prediction unavailable')
            ranked = []
            excluded = 0
            for cluster in clusters:
                x,y = self.centroid(cluster)
                error = math.hypot(x-target.x,y-target.y)
                angle = math.degrees(lidar_to_robot_angle(math.atan2(y,x)))
                if any(d['class_name'].strip().lower() != 'person' and d['left_angle']-YOLO_MATCH_MARGIN_DEG <= angle <= d['right_angle']+YOLO_MATCH_MARGIN_DEG for d in detections):
                    excluded += 1
                    continue
                if error <= MATCH_RADIUS:
                    ranked.append((error,cluster))
            ranked.sort(key=lambda a:a[0])
            if not ranked:
                return reject(f'no candidate within gate; clusters={len(clusters)} excluded={excluded}')
            if len(ranked)>1 and ranked[1][0]-ranked[0][0]<AMBIGUITY_MARGIN:
                return reject(f'ambiguous candidates={[(round(e,4),len(c)) for e,c in ranked[:4]]}')
            error, candidate = ranked[0]
            stamp = scan.header.stamp.sec + scan.header.stamp.nanosec*1e-9
            continuous = self.last_match_stamp is not None and 0 < stamp-self.last_match_stamp <= .25
            separation = ranked[1][0]-error if len(ranked)>1 else math.inf
            strong, limit, margin = extension_confidence(len(candidate), error, continuous, separation)
            self.strong_matches = self.strong_matches+1 if strong else 0
            if now-self.last_fusion > LIDAR_HOLD and self.strong_matches < 3:
                return reject(f'extension gate points={len(candidate)} error={error:.4f} continuous={continuous} strong={self.strong_matches} limit={limit:.3f} separation={separation:.4f} required_gap={margin:.3f}')
            self.get_logger().info(f'[LIDAR_TRACK] Error={error:.3f}m | Hold={now-self.last_fusion:.3f}s | Points={len(candidate)} | Strong={self.strong_matches} | Limit={limit:.3f} | Gap={separation:.4f} | Qualified={strong}')
            return candidate

        def scan_callback(self, msg):
            with self.data_lock:
                self.scan_data = msg
                self.last_scan_time = time.monotonic()

        def invalidate(self, reason):
            self.get_logger().warn(
                '[TRACK FAILED] ' + reason,
                throttle_duration_sec=1.0
            )
            self.valid = False
            self.mode = "TRACK_LOST"
            self.last_fusion = None
            self.last_match_stamp = None
            self.strong_matches = 0
            self.seed = None

        def extract_lidar_clusters(self, scan, limit=CAMERA_HALF_FOV_DEG):
            if not scan.ranges or scan.angle_increment == 0.0:
                return []

            points = []

            for i, distance in enumerate(scan.ranges):
                if not math.isfinite(distance):
                    continue

                if distance < scan.range_min or distance > scan.range_max:
                    continue

                raw_angle = scan.angle_min + i * scan.angle_increment
                robot_angle = lidar_to_robot_angle(raw_angle)
                robot_angle_deg = math.degrees(robot_angle)

                # 카메라 시야각 안쪽의 전방 장애물만 후보로 사용
                if abs(robot_angle_deg) > limit:
                    continue

                points.append({
                    'raw_angle': raw_angle,
                    'robot_angle': robot_angle,
                    'distance': float(distance)
                })

            if not points:
                return []

            # 로봇 기준 각도 순으로 정렬: 왼쪽(-) -> 오른쪽(+)
            points.sort(key=lambda p: p['robot_angle'])

            clusters = []
            current_cluster = [points[0]]

            for point in points[1:]:
                previous = current_cluster[-1]

                range_difference = abs(
                    point['distance'] - previous['distance']
                )
                angle_gap_deg = abs(math.degrees(
                    point['robot_angle'] - previous['robot_angle']
                ))

                if (
                    range_difference <= CLUSTER_DISTANCE_THRESHOLD
                    and angle_gap_deg <= CLUSTER_MAX_GAP_DEG
                ):
                    current_cluster.append(point)
                else:
                    if len(current_cluster) >= CLUSTER_MIN_POINTS:
                        clusters.append(current_cluster)
                    current_cluster = [point]

            if len(current_cluster) >= CLUSTER_MIN_POINTS:
                clusters.append(current_cluster)

            return clusters

        # ======================================
        # 2) 군집 중심 각도 / 거리 계산
        # ======================================

        @staticmethod
        def get_cluster_info(cluster):
            angle = math.atan2(
                sum(math.sin(p['robot_angle']) for p in cluster),
                sum(math.cos(p['robot_angle']) for p in cluster)
            )

            # 장애물 표면까지의 보수적인 거리: 군집 내 최소 거리
            distance = min(p['distance'] for p in cluster)

            return angle, distance

        @staticmethod
        def association_quality(cluster, person, nearest):
            # Soft support: distant targets naturally have fewer returns.
            angles = [math.degrees(p['robot_angle']) for p in cluster]
            lo, hi = person['left_angle'], person['right_angle']
            overlap = sum(lo <= a <= hi for a in angles) / len(angles)
            depth = sorted(p['distance'] for p in cluster)[len(cluster)//2]
            support = min(1.0, len(cluster)*max(depth, .15)/2.0)
            foreground = math.exp(-max(0.0, depth-nearest)/.12)
            return .45*foreground + .35*support + .20*overlap

        def seed_box_pool(self, scan, clusters, candidates, person):
            """12-22 사본: 처음 잡기 후보 = 상자 각도 ±SEED_WIDE_DEG 안 · 상자 거리 ±SEED_BOX_TOL_M 안.
            (후보, nearest) 또는 맞는 덩어리가 없으면 None."""
            box_m = person['distance_m']
            info = lambda c: (math.degrees(self.get_cluster_info(c)[0]), self.get_cluster_info(c)[1])
            lo0, hi0 = person['left_angle']-YOLO_MATCH_MARGIN_DEG, person['right_angle']+YOLO_MATCH_MARGIN_DEG
            lo, hi = person['left_angle']-SEED_WIDE_DEG, person['right_angle']+SEED_WIDE_DEG
            fits = lambda c: abs(info(c)[1]-box_m) <= SEED_BOX_TOL_M
            # 원래 각도(±3°) 안 덩어리는 이미 신원 검사를 거쳤다: 넓힌 부분만 새로 검사한다
            extra = [c for c in clusters if not lo0 <= info(c)[0] <= hi0 and lo <= info(c)[0] <= hi and fits(c)]
            pool = list(candidates) + self.identity_candidates(scan, extra, person)
            near = [c for c in pool if fits(c)]
            if not near:
                self.increment('seed_wait')
                seen = [(round(info(c)[0], 1), round(info(c)[1], 3)) for c in clusters if lo <= info(c)[0] <= hi]
                self.get_logger().warn(
                    f'[SEED BOX WAIT] box {box_m:.3f} m [{lo:+.1f}, {hi:+.1f}] deg: no cluster within '
                    f'{SEED_BOX_TOL_M:.2f} m | clusters (deg, m) {seen}', throttle_duration_sec=.3)
                return None
            if [id(c) for c in near] != [id(c) for c in candidates]:
                self.get_logger().info(
                    f'[SEED BOX DIST] box {box_m:.3f} m [{lo:+.1f}, {hi:+.1f}] deg: keep '
                    f'{[(round(info(c)[0], 1), round(info(c)[1], 3)) for c in near]} of '
                    f'{[(round(info(c)[0], 1), round(info(c)[1], 3)) for c in pool]}', throttle_duration_sec=.3)
            nearest = min(sorted(p['distance'] for p in c)[len(c)//2] for c in near)
            return near, nearest

        def process_fusion(self, detections, scan_snapshot=None):
            now = time.monotonic()
            with self.data_lock:
                scan = self.scan_data
                last_scan_time = self.last_scan_time
            if scan_snapshot is not None:
                scan, last_scan_time = scan_snapshot
            now = time.monotonic()
            if scan is None or now - last_scan_time > 0.25:
                self.invalidate('No fresh scan')
                return
            stamp = scan.header.stamp
            stamp_key = (stamp.sec, stamp.nanosec)
            if self.last_stamp is not None and stamp_key <= self.last_stamp:
                return
            self.last_stamp = stamp_key
            age = (self.get_clock().now()-Time.from_msg(stamp)).nanoseconds/1e9
            if not (-0.05 <= age <= 0.5):
                self.invalidate(f'Stale scan timestamp | Age={age:.3f}s | ReceiptAge={now-last_scan_time:.3f}s')
                return
            people = [d for d in detections if d['class_name'].strip().lower() == 'person']
            clusters = self.extract_lidar_clusters(scan)
            if len(people) > 1:
                self.invalidate('Multiple people: ambiguous identity')
                return
            if self.reselect_pending:
                with self.data_lock:
                    still_valid = self.kf_valid and now-self.kf_valid_time <= .3
                if still_valid:
                    return
                self.reselect_pending = False
                self.seed = None
                self.challenger = None
            cluster = None
            candidates = []
            if not people:
                self.challenger = None
                if self.bridge_initial_miss(scan, clusters, detections):
                    return
            if people:
                person = people[0]
                candidates = [c for c in clusters if person['left_angle']-YOLO_MATCH_MARGIN_DEG <= math.degrees(self.get_cluster_info(c)[0]) <= person['right_angle']+YOLO_MATCH_MARGIN_DEG]
                candidates = self.identity_candidates(scan,candidates,person)
                nearest = min((sorted(p['distance'] for p in c)[len(c)//2] for c in candidates), default=0.0)
                quality = lambda c: self.association_quality(c, person, nearest) - self.penalties[id(c)]
                best = max(candidates, key=quality) if candidates else None
                target = self.predicted_target(scan)
                with self.data_lock:
                    established = self.kf_valid and now-self.kf_valid_time <= 0.3
                if self.reselect_pending:
                    if established:
                        return  # Stop measurements; existing KF watchdog expires naturally.
                    self.reselect_pending = False
                    self.seed = None
                    self.challenger = None
                    target = None
                # 12-22 사본 A 보강: 처음 잡을 때는 상자 각도 ±10° 안, 상자 라이다 거리 ±0.15 m 안의 덩어리만 본다.
                # 맞는 덩어리가 없으면 잡지 않고 기다린다(뒤쪽 물체를 사람으로 잡지 않게). V424_SEED_BOX_DIST=0이면 원본
                # 12-22 사본: 처음 잡기 전에 오래된 신원 기억(사람 위치)을 버린다. 대기 중 추적한 옛 위치(실물 170 s 전)와
                # 0.4 m 넘게 떨어졌다고 인형을 탈락시켰다. V424_ID_STALE_S=0이면 원본
                stale_s = float(os.getenv('V424_ID_STALE_S', '2.0'))
                anchor = getattr(getattr(self, 'identity', None), 'anchor', None)
                if target is None and not established and stale_s > 0 and anchor is not None:
                    age = (stamp.sec*10**9 + stamp.nanosec - anchor.ns)*1e-9
                    if age > stale_s:
                        self.identity = type(self.identity)()
                        self.seed = None
                        self.get_logger().warn(f'[V424 ID STALE RESET] identity anchor {age:.1f}s old > {stale_s:.1f}s: forget')
                if (target is None and not established and os.getenv('V424_SEED_BOX_DIST', '1') == '1'
                        and person.get('distance_m') is not None):
                    pool = self.seed_box_pool(scan, clusters, candidates, person)
                    if pool is None:
                        return
                    candidates, nearest = pool
                if target is not None:
                    ranked = sorted(((math.hypot(x-target.x,y-target.y), i, c) for i,c in enumerate(candidates) for x,y in [self.centroid(c)]), key=lambda v:v[0])
                    self.seed = None
                    if ranked and ranked[0][0] <= MATCH_RADIUS and (len(ranked)==1 or ranked[1][0]-ranked[0][0]>=AMBIGUITY_MARGIN):
                        cluster = ranked[0][2]
                        # Only challenge a weak, substantially farther tracked cluster.
                        old_depth = self.get_cluster_info(cluster)[1]
                        new_depth = self.get_cluster_info(best)[1]
                        if (best is not cluster and len(best) >= 6 and len(best) >= 2*len(cluster)
                                and old_depth-new_depth >= .10 and quality(best)-quality(cluster) >= .25):
                            try:
                                tf = self.lookup_bounded('odom', scan.header.frame_id, Time.from_msg(stamp))
                                p = PointStamped(); p.header = scan.header
                                p.point.x,p.point.y = self.centroid(best)
                                q = do_transform_point(p,tf).point
                                t = stamp.sec + stamp.nanosec*1e-9
                                prev = self.challenger
                                n = prev[3]+1 if prev and 0 < t-prev[2] <= .25 and math.hypot(q.x-prev[0],q.y-prev[1]) <= .04 else 1
                                self.challenger = (q.x,q.y,t,n)
                                self.get_logger().warn(f'[QUALITY CHALLENGE] N={n}/3 old={quality(cluster):.3f} new={quality(best):.3f} depth={old_depth:.3f}->{new_depth:.3f}')
                                if n >= 3:
                                    self.increment('reselect')
                                    self.reselect_pending = True
                                    self.invalidate('Quality challenger confirmed; waiting for KF expiry')
                                    self.get_logger().warn('[QUALITY RESELECT] Measurements suspended until KF invalid')
                                    return
                            except TransformException:
                                self.challenger = None
                        else:
                            self.challenger = None
                        self.get_logger().info(f'[GATED FUSION] Error={ranked[0][0]:.3f}m | Candidates={len(candidates)}')
                    else:
                        self.challenger = None
                        self.increment('gate_reject')
                        self.get_logger().warn(f'[MATCH REJECT] candidates={len(ranked)} errors={[round(v[0],3) for v in ranked[:2]]} points={[len(v[2]) for v in ranked[:4]]}', throttle_duration_sec=.5)
                elif not established and candidates:
                    # Do not count multiple scans against one camera frame as
                    # independent initial/reacquisition observations.
                    if self.frame_ns <= self.last_seed_frame:
                        self.increment('seed_wait')
                        self.get_logger().info('[V415 SEED WAIT] repeated or old video frame')
                        return
                    self.last_seed_frame = self.frame_ns
                    if (self.identity.anchor is not None and len(candidates)>1
                            and stamp.sec*10**9+stamp.nanosec-self.identity.anchor.ns>=500_000_000):
                        self.seed = None
                        self.increment('quality_reject')
                        self.get_logger().warn('[V415 ID HOLD] ambiguous reacquisition')
                        return
                    # Bootstrap in odom, never assume the robot is stationary.
                    try:
                        tf = self.lookup_bounded('odom', scan.header.frame_id, Time.from_msg(stamp))
                        ranked = sorted(candidates, key=quality, reverse=True)
                        c = ranked[0]
                        self.get_logger().info(f'[QUALITY SEED] scores={[(round(quality(a),3),len(a),round(self.get_cluster_info(a)[1],3)) for a in ranked]}')
                        if len(ranked)>1 and quality(c)-quality(ranked[1]) < .08:
                            self.increment('quality_reject')
                            self.seed = None
                            return
                        p = PointStamped(); p.header = scan.header
                        p.point.x,p.point.y = self.centroid(c)
                        q = do_transform_point(p,tf).point
                        t = stamp.sec + stamp.nanosec*1e-9
                        prev = self.seed
                        consistent = prev is not None and 0 < t-prev[2] <= .25 and math.hypot(q.x-prev[0],q.y-prev[1]) <= .04
                        if prev is not None and not consistent:
                            self.increment('seed_reset')
                            self.get_logger().warn(f'[SEED RESET] dt={t-prev[2]:.3f}s displacement={math.hypot(q.x-prev[0],q.y-prev[1]):.3f}m')
                        if self.pending_gap:
                            # Reconfirm with an actual YOLO match, not a prediction.
                            consistent = (consistent and not self.ever_kf_valid and len(c)>=6
                                          and len([a for a in ranked if abs(self.get_cluster_info(a)[1]-self.get_cluster_info(c)[1])<=.055])==1)
                            tag = 'RESUME' if consistent else 'RESET'
                            self.get_logger().info(f'[V424 SEED {tag}] fresh paired observation')
                            self.pending_gap = False
                        n = prev[3]+1 if consistent else 1
                        self.seed = (q.x,q.y,t,n)
                        if n == 3 and self.identity.anchor is not None:
                            self.get_logger().info(f'[V415 SEED READY] 3 distinct frames, stamp={t:.6f}')
                        if n >= 3:
                            cluster = c
                        else:
                            self.increment('seed_wait')
                            self.get_logger().info(f'[SEED WAIT] N={n}/3')
                            return
                    except TransformException as exc:
                        self.increment('seed_wait')
                        self.seed = None
                        self.increment('seed_tf_fail')
                        self.get_logger().warn(f'[SEED TF FAIL] {exc}', throttle_duration_sec=.5)
                        return
            if cluster is None:
                self.seed = None
                self.increment('missing')
                cluster = self.fallback_cluster(scan, self.extract_lidar_clusters(scan, SIDE_FOV), detections)
                if cluster is None:
                    self.increment('failed')
                    self.strong_matches = 0
                    self.seed = None
                    # Preserve the original fusion timestamp until the bounded hold expires.
                    if self.last_fusion is None or now-self.last_fusion > EXTENDED_HOLD:
                        self.invalidate('Association/fallback unavailable')
                    else:
                        self.get_logger().warn('[ASSOCIATION MISS] No safe match', throttle_duration_sec=.5)
                    return
                if not self.identity_candidates(scan,[cluster]):
                    self.confirmation.reset()
                    self.strong_matches = 0
                    self.increment('failed')
                    self.seed = None
                    return
                self.increment('lidar')
                self.mode = 'LIDAR_TRACK'
            else:
                if self.mode == 'LIDAR_TRACK':
                    self.increment('reacquired')
                    self.get_logger().info('[REACQUIRED] YOLO fusion resumed')
                self.last_fusion = now
                self.strong_matches = 0
                self.mode = 'FUSION_TRACK'
                self.increment('fusion')
                self.get_logger().info(f'[FUSION_TRACK] Candidates={len(candidates)} | Points={len(cluster)}')

            if (self.get_clock().now()-Time.from_msg(stamp)).nanoseconds/1e9 > .5:
                self.invalidate("Scan expired during matching")
                return
            self.last_match_stamp = stamp.sec + stamp.nanosec*1e-9
            # Cartesian centroid of measured surface, not physical body center.
            x = sum(p['distance'] * math.cos(p['robot_angle']) for p in cluster) / len(cluster)
            y = -sum(p['distance'] * math.sin(p['robot_angle']) for p in cluster) / len(cluster)
            distance = math.hypot(x, y)
            angle = math.degrees(math.atan2(-y, x))
            # Publish in the actual LiDAR frame, using its original angles.
            point = PointStamped()
            point.header = scan.header
            point.point.x = sum(p['distance'] * math.cos(p['raw_angle']) for p in cluster) / len(cluster)
            point.point.y = sum(p['distance'] * math.sin(p['raw_angle']) for p in cluster) / len(cluster)
            self.record_identity(cluster)
            self.point_pub.publish(point)
            self.valid = True
            self.get_logger().info(
                f'[HUMAN TRACKING] t={stamp.sec}.{stamp.nanosec:09d} | '
                f'X={x:.3f} m | Y={y:.3f} m | Distance={distance:.3f} m | '
                f'Angle={angle:+.1f} deg | Points={len(cluster)}')

    return SimpleNamespace(**locals())


# ── 대상 연속성 확인 ────────────────────────────────────────
@cache
def _identity_v415():
    """Single scale-model target. All positions in odom, time in scan nanoseconds."""
    from dataclasses import dataclass
    import math
    from collections import deque
    from statistics import median

    # Experimental scale model limits. Never used to change planner clearance.
    NEAR_SHIFT = .25
    MAX_PREDICTION_TIME = 2.0
    MAX_EVIDENCE_AGE = 3.0
    MAX_RESIDUAL = .075
    MAX_VELOCITY_SPREAD = .05
    MIN_SPEED = .09
    MIN_HISTORY = 3

    def visual_scale(detection, forward_depth):
        """Relative size proxy for the same upright doll and camera. Not metric height."""
        if not detection or detection.get("class_name","").strip().lower() != "person":
            return None
        height = detection.get('height_frac')
        if (detection.get('clipped',True) or not isinstance(height,(int,float))
                or not 0 < height <= 1 or not math.isfinite(forward_depth) or forward_depth <= 0):
            return None
        return float(height)*forward_depth


    MAX_SPEED = .18    # experimental target bound, m/s
    SLACK = .045       # combined centroid and pose uncertainty, m
    MAX_SHIFT = .40    # stop widening search after a long gap
    MAX_WIDTH = .12    # conservative upper bound on observed cluster extent

    @dataclass(frozen=True)
    class Sample:
        ns: int
        x: float
        y: float
        width: float
        scale: float | None = None
        frame_ns: int = 0

    def extent(cluster):
        # Diameter of the Cartesian bounding box, independent of scan index gaps.
        xy = [(p['distance']*math.cos(p['raw_angle']),
               p['distance']*math.sin(p['raw_angle'])) for p in cluster]
        if not xy or not all(math.isfinite(v) for pair in xy for v in pair):
            return math.inf
        xs,ys = zip(*xy)
        return math.hypot(max(xs)-min(xs),max(ys)-min(ys))

    class Identity:
        def __init__(self):
            self.anchor = None
            # Bounded history of confirmed matched observations, never rejected seeds.
            self.history = deque(maxlen=7)
            self.scales = deque(maxlen=7)
            self.velocity = (0.,0.)
            self.provisional = None

        def check(self, q):
            if q.ns <= 0 or not all(math.isfinite(z) for z in (q.x,q.y,q.width)):
                return False,0.,'INVALID'
            if q.scale is not None and (not math.isfinite(q.scale) or q.scale<=0):
                return False,0.,'INVALID_SCALE'
            a = self.anchor or self.provisional
            limit = MAX_WIDTH
            details = f'width={q.width:.3f}'
            if a:
                dt = (q.ns-a.ns)*1e-9
                if dt <= 0:
                    return False,0.,'OLD'
                d = math.hypot(q.x-a.x,q.y-a.y)
                bound = min(MAX_SHIFT,SLACK+MAX_SPEED*dt)
                details += f' dt={dt:.3f} shift={d:.3f} max_shift={bound:.3f}'
                if d > bound:
                    return False,0.,'DISPLACEMENT '+details
                limit = min(limit,max(.065,2.2*a.width+.015))
            if q.width <= 0 or q.width > limit:
                return False,0.,f'WIDTH {details} limit={limit:.3f}'
            if not a:
                return True,0.,'INITIAL '+details
            ratio = None
            if q.scale is not None and len(self.scales)>=MIN_HISTORY:
                ratio = q.scale / median(x[1] for x in self.scales)
                details += f' size_ratio={ratio:.3f}'
                if dt >= .5 and not .68 <= ratio <= 1.32:
                    return False,0.,'BOX_SCALE '+details
            if d > NEAR_SHIFT:
                # A late observation may be farther than 25cm only if the last
                # coherent trajectory AND recent visual scale support it.
                # The wider original speed/width gates remain hard limits.
                if (not self.anchor or dt>MAX_EVIDENCE_AGE or len(self.history)<MIN_HISTORY):
                    return False,0.,'NO_RECENT_MOTION '+details
                recent = list(self.history)[-MIN_HISTORY:]
                vx = median(v[1] for v in recent)
                vy = median(v[2] for v in recent)
                if (math.hypot(vx,vy)<MIN_SPEED or
                        any(math.hypot(v[1]-vx,v[2]-vy)>MAX_VELOCITY_SPREAD for v in recent)):
                    return False,0.,'MOTION_UNCERTAIN '+details
                t = min(dt,MAX_PREDICTION_TIME)
                err = math.hypot(q.x-a.x-vx*t,q.y-a.y-vy*t)
                details += f' motion_error={err:.3f}'
                if err > MAX_RESIDUAL:
                    return False,0.,'MOTION_MISMATCH '+details
                if (ratio is None or not .80<=ratio<=1.20 or q.frame_ns<=self.scales[-1][0]
                        or self.anchor.ns-self.scales[-MIN_HISTORY][2]>1_500_000_000):
                    return False,0.,'NEED_VISUAL_MATCH '+details
                return True, .22*err/MAX_RESIDUAL+.12*min(1.,abs(q.width-a.width)/.05),'MOTION_AND_SIZE '+details
            vx,vy = self.velocity
            t = min(dt,.5)
            residual = math.hypot(q.x-a.x-vx*t,q.y-a.y-vy*t)
            penalty = .22*min(1.,residual/bound)+.12*min(1.,abs(q.width-a.width)/.05)
            return True,penalty,f'CONSISTENT {details} predicted_error={residual:.3f}'

        def observe(self,q):
            if self.anchor is None and self.provisional is None:
                self.provisional = q

        def confirm(self,q,vx,vy):
            if self.anchor and q.ns <= self.anchor.ns:
                return False
            if not all(math.isfinite(v) for v in (vx,vy)):
                return False
            if q == self.provisional and self.anchor is None:
                if not Identity().check(q)[0]:
                    return False
            elif not self.check(q)[0]:
                return False
            k = MAX_SPEED/max(MAX_SPEED,math.hypot(vx,vy))
            self.velocity = (vx*k,vy*k)
            if self.anchor and q.ns-self.anchor.ns>250_000_000:
                self.history.clear()
            self.history.append((q.ns,*self.velocity))
            if q.scale is not None and q.frame_ns>0 and (not self.scales or q.frame_ns>self.scales[-1][0]):
                self.scales.append((q.frame_ns,q.scale,q.ns))
            self.anchor = q
            self.provisional = None
            return True

    return SimpleNamespace(**locals())


# ── 추적 재획득 및 새 예측 확인 ────────────────────────────────────────
@cache
def _recovery_v413():
    """Pure, bounded association recovery and fresh-observation interlock."""
    import math

    RECOVERY_WINDOW = 1.25   # seconds from last accepted KF state; search only
    FUSION_WINDOW = 3.0      # never extend V4.12's vision-confirmation lifetime
    MATCH_ERROR = .020
    AMBIGUITY_GAP = .025
    MIN_POINTS = 6
    MIN_SCANS = 3
    MAX_GAP = .25

    def strict_match(target, clusters):
        """clusters: sequence of (x, y, point_count); return index or None.
        Even a sparse competitor participates in ambiguity rejection.
        """
        if not all(math.isfinite(v) for v in target):
            return None
        ranked = sorted((math.hypot(x-target[0], y-target[1]), i, n)
                        for i,(x,y,n) in enumerate(clusters)
                        if math.isfinite(x) and math.isfinite(y))
        if not ranked:
            return None
        error, i, n = ranked[0]
        if error > MATCH_ERROR or n < MIN_POINTS:
            return None
        if len(ranked)>1 and ranked[1][0]-error < AMBIGUITY_GAP:
            return None
        return i

    def search_allowed(dt, age, fusion_age, angle, vision_fresh, person_count):
        return (vision_fresh and person_count == 0 and
                all(math.isfinite(v) for v in (dt,age,fusion_age,angle)) and
                0 <= dt <= RECOVERY_WINDOW and 0 <= age <= RECOVERY_WINDOW and
                0 <= fusion_age <= FUSION_WINDOW and 34 < abs(angle) <= 100)

    class ScanConfirmation:
        def __init__(self):
            self.reset()

        def reset(self):
            self.last = None
            self.count = 0

        def accept(self, stamp_ns, x, y):
            if not all(math.isfinite(v) for v in (x,y)):
                self.reset()
                return False
            if self.last is not None:
                old, ox, oy = self.last
                dt = (stamp_ns-old)*1e-9
                if dt <= 0:
                    return False
                if dt > MAX_GAP or math.hypot(x-ox,y-oy) > .04:
                    self.count = 0
            self.last = (stamp_ns,x,y)
            self.count += 1
            return self.count >= MIN_SCANS

    class FreshGate:
        """A new prediction must be anchored to accepted observations; no stale path
        can unlock a hold. Two distinct state stamps after a gap are required."""
        def __init__(self):
            self.reset()

        def reset(self):
            self.epoch = None
            self.last = None
            self.count = 0

        def accept(self, now_ns, path_ns, obs_ns, epoch_ns, receipt_age):
            if not (0 <= receipt_age <= .3 and 0 < epoch_ns <= path_ns <= obs_ns <= now_ns
                    and 0 <= (now_ns-path_ns)*1e-9 <= .3
                    and 0 <= (now_ns-obs_ns)*1e-9 <= .3):
                self.reset()
                return False
            if self.epoch != epoch_ns:
                self.reset()
                self.epoch = epoch_ns
            if self.last is None or path_ns > self.last:
                self.count += 1
                self.last = path_ns
            elif path_ns < self.last:
                self.reset()
                return False
            return self.count >= 2

    return SimpleNamespace(**locals())


# ── 인형 추적 및 상태 발행 ────────────────────────────────────────
@cache
def _human_tracking_v415():
    """V4.15: Reacquisition using confirmed motion and visual scale.
    Cached KF is a search prior ONLY; only current LiDAR observations are published.
    """
    import json
    import math
    import time
    from std_msgs.msg import String
    Identity = _identity_v415().Identity
    Sample = _identity_v415().Sample
    extent = _identity_v415().extent
    visual_scale = _identity_v415().visual_scale
    Previous = _association_core_v415().AssociationCore
    Time = _association_core_v415().Time
    PointStamped = _association_core_v415().PointStamped
    do_transform_point = _association_core_v415().do_transform_point
    TransformException = _association_core_v415().TransformException
    lidar_to_robot_angle = _association_core_v415().lidar_to_robot_angle
    SIDE_FOV = _association_core_v415().SIDE_FOV
    ScanConfirmation = _recovery_v413().ScanConfirmation
    strict_match = _recovery_v413().strict_match
    search_allowed = _recovery_v413().search_allowed

    HEALTH_TOPIC = T('/human_tracking/measurement_health')

    def stamp_ns(stamp):
        return stamp.sec*10**9 + stamp.nanosec

    class HumanTracking(Previous):
        def __init__(self):
            super().__init__()
            self.identity = Identity()
            self.frame_ns = 0
            self.last_seed_frame = 0
            self.pending_gap = False
            self.ever_kf_valid = False
            self.samples = {}
            self.pending_state = None
            self.rejects = 0
            self.last_good_state = None
            self.confirmation = ScanConfirmation()
            self.vision_fresh = False
            self.health_epoch = None
            self.health_pub = self.create_publisher(String, HEALTH_TOPIC, 10)
            self.recovery_used = False
            self.recovery_hits = 0
            self.get_logger().info('[V4.15 START] bounded recovery; no motor control')

        def print_statistics(self):
            with self.data_lock:
                counts = self.counts.copy()
            self.get_logger().info("[V4.15 STATS] " + " | ".join(f"{k}={v}" for k,v in counts.items()) + f" | recovery_hits={self.recovery_hits} | id_rejects={self.rejects}")

        def state_callback(self, msg):
            super().state_callback(msg)
            with self.data_lock:
                if self.kf_valid:
                    self._cache_state(msg)

        def valid_callback(self, msg):
            if msg.data:
                self.ever_kf_valid = True
            super().valid_callback(msg)
            with self.data_lock:
                if msg.data and self.kf_state is not None:
                    self._cache_state(self.kf_state)

        def _cache_state(self, state):
            # Called under data_lock. Keep only a monotonic, valid odom prior.
            ns = stamp_ns(state.header.stamp)
            p, v = state.pose.pose.position, state.twist.twist.linear
            if (state.header.frame_id == 'odom' and state.child_frame_id == 'tracked_person'
                    and 0 <= (self.get_clock().now().nanoseconds-ns)*1e-9 <= .5
                    and all(math.isfinite(a) for a in (p.x,p.y,v.x,v.y))
                    and (self.last_good_state is None or ns > self.last_good_state[0])):
                self.last_good_state = (ns,p.x,p.y,v.x,v.y)
                self.pending_state = (ns,v.x,v.y)

        def health(self, valid, ns=0, mode='UNAVAILABLE'):
            if not valid:
                self.health_epoch = None
            elif self.health_epoch is None:
                self.health_epoch = ns
            self.health_pub.publish(String(data=json.dumps(dict(
                valid=bool(valid), stamp_ns=ns, frame_ns=self.frame_ns, epoch_ns=self.health_epoch or 0, mode=mode))))

        def unavailable(self, reason):
            self.seed = None
            self.confirmation.reset()
            self.health(False, mode=reason)
            self.get_logger().warn('[V415 TRACK HOLD] '+reason, throttle_duration_sec=.5)

        def process_fusion(self, detections, scan_snapshot=None, vision_fresh=False, frame_ns=0):
            with self.data_lock:
                pending = self.pending_state
                self.pending_state = None
            if pending and pending[0] in self.samples:
                old_ref = self.identity.anchor
                accepted = self.identity.confirm(self.samples[pending[0]],*pending[1:])
                if accepted and (old_ref is None or pending[0]-old_ref.ns>500_000_000):
                    self.get_logger().info(f'[V415 KF ANCHOR] stamp_ns={pending[0]} after_gap={old_ref is not None}')
            self.frame_ns = frame_ns
            with self.data_lock:
                valid_kf = self.kf_valid
            if self.seed is not None and valid_kf:
                self.seed = None
            self.penalties = {}
            self.current = {}
            self.vision_fresh = vision_fresh
            if (not vision_fresh or not isinstance(frame_ns,int) or frame_ns<=0
                    or (scan_snapshot is not None and abs(frame_ns-stamp_ns(scan_snapshot[0].header.stamp))>150_000_000)):
                self.unavailable('vision/scan synchronization unavailable')
                return
            self.recovery_used = False
            people = sum(d['class_name'].strip().lower() == 'person' for d in detections)
            if people > 1:
                with self.data_lock:
                    self.last_good_state = None
                self.confirmation.reset()
            if self.seed is None:
                self.pending_gap = False
            old = self.last_match_stamp
            super().process_fusion(detections, scan_snapshot)
            # The parent sets last_match_stamp only when it actually publishes a scan point.
            if self.last_match_stamp is not None and self.last_match_stamp != old:
                scan = scan_snapshot[0] if scan_snapshot is not None else self.scan_data
                self.health(True, stamp_ns(scan.header.stamp),
                            'SIDE_RECOVERY' if self.recovery_used else self.mode)
                if self.mode == 'FUSION_TRACK':
                    self.confirmation.reset()
            elif self.pending_gap and self.seed is not None:
                self.health(False, mode='INITIAL_GAP')
            elif not detections and scan_snapshot is not None:
                self.health(False, stamp_ns(scan_snapshot[0].header.stamp), mode='EMPTY_SYNC')
            else:
                self.health(False, mode='NO_CONFIRMED_MEASUREMENT')

        def bridge_initial_miss(self, scan, clusters, detections):
            """Remember the count for one missing box. Never emit a synthetic point."""
            seed = self.seed
            if (self.ever_kf_valid or seed is None or self.pending_gap or detections
                    or not self.vision_fresh or self.frame_ns <= self.last_seed_frame):
                return False
            ns = stamp_ns(scan.header.stamp)
            dt = ns*1e-9 - seed[2]
            age = (self.get_clock().now().nanoseconds-ns)*1e-9
            if not (0 < dt <= .15 and 0 <= age <= .3):
                return False
            try:
                tf = self.lookup_bounded('odom',scan.header.frame_id,Time.from_msg(scan.header.stamp))
                nearby = []
                for cluster in clusters:
                    p = PointStamped()
                    p.header = scan.header
                    p.point.x,p.point.y = self.centroid(cluster)
                    q = do_transform_point(p,tf).point
                    shift = math.hypot(q.x-seed[0],q.y-seed[1])
                    if shift <= .08:
                        nearby.append((shift,cluster))
            except TransformException:
                return False
            if len(nearby)!=1:
                return False
            shift, cluster = nearby[0]
            if shift > .03 or len(cluster)<6 or not 0 < extent(cluster)<=.12:
                return False
            self.pending_gap = True
            self.last_seed_frame = self.frame_ns
            self.get_logger().info(f'[V424 SEED HOLD] count={seed[3]} dt={dt:.3f} shift={shift:.3f} points={len(cluster)} no publication')
            return True

        def fallback_cluster(self, scan, clusters, detections):
            if not self.vision_fresh:
                self.confirmation.reset()
                return None
            normal = super().fallback_cluster(scan, clusters, detections)
            if normal is not None:
                self.confirmation.reset()
                return normal
            # Do not use the historical prior in camera view or ambiguous person scenes.
            people = sum(d['class_name'].strip().lower() == 'person' for d in detections)
            with self.data_lock:
                prior = self.last_good_state
            if prior is None or self.last_fusion is None or people:
                self.confirmation.reset()
                return None
            ns = stamp_ns(scan.header.stamp)
            old_ns,x,y,vx,vy = prior
            dt = (ns-old_ns)*1e-9
            age = (self.get_clock().now().nanoseconds-old_ns)*1e-9
            fusion_age = time.monotonic()-self.last_fusion
            if not search_allowed(dt,age,fusion_age,50,self.vision_fresh,people):
                self.confirmation.reset()
                return None
            try:
                stamp = Time.from_msg(scan.header.stamp)
                tf = self.lookup_bounded(scan.header.frame_id,'odom',stamp)
                p = PointStamped()
                p.header.frame_id = 'odom'
                p.header.stamp = scan.header.stamp
                p.point.x,p.point.y = x+vx*dt,y+vy*dt
                target = do_transform_point(p,tf).point
                angle = math.degrees(lidar_to_robot_angle(math.atan2(target.y,target.x)))
                if not search_allowed(dt,age,fusion_age,angle,self.vision_fresh,people):
                    self.confirmation.reset()
                    return None
                values = [(*self.centroid(c),len(c)) for c in clusters]
                i = strict_match((target.x,target.y),values)
                if i is None:
                    self.confirmation.reset()
                    self.get_logger().warn('[V415 RECOVERY REJECT] sparse, distant or ambiguous cluster',throttle_duration_sec=.5)
                    return None
                cx,cy,n = values[i]
                candidate_angle = math.degrees(lidar_to_robot_angle(math.atan2(cy,cx)))
                if not 34 < abs(candidate_angle) <= SIDE_FOV:
                    self.confirmation.reset()
                    return None
                if any(d['class_name'].strip().lower() != 'person' and
                       d['left_angle']-3 <= candidate_angle <= d['right_angle']+3
                       for d in detections):
                    self.confirmation.reset()
                    return None
                tf2 = self.lookup_bounded('odom',scan.header.frame_id,stamp)
                p.header = scan.header
                p.point.x,p.point.y = cx,cy
                q = do_transform_point(p,tf2).point
                if not all(math.isfinite(z) for z in (q.x,q.y)):
                    self.confirmation.reset()
                    return None
                confirmed = self.confirmation.accept(ns,q.x,q.y)
                if not confirmed:
                    self.get_logger().info(f'[V415 RECOVERY WAIT] scans={self.confirmation.count}/3 angle={angle:.1f}')
                    return None
                self.recovery_used = True
                # Count only after the final identity gate.
                self.get_logger().info(f'[V415 SIDE CANDIDATE] scans={self.confirmation.count} points={n} error={math.hypot(cx-target.x,cy-target.y):.3f} age={age:.3f}')
                return clusters[i]
            except TransformException as exc:
                self.confirmation.reset()
                self.get_logger().warn(f'[V415 RECOVERY TF FAIL] {exc}',throttle_duration_sec=.5)
                return None

        def identity_candidates(self,scan,clusters,person=None):
            if not clusters:
                return []
            try:
                tf = self.lookup_bounded('odom',scan.header.frame_id,Time.from_msg(scan.header.stamp))
            except TransformException as exc:
                self.get_logger().warn(f'[V415 ID REJECT] TF {exc}',throttle_duration_sec=.5)
                return []
            passed = []
            for c in clusters:
                p = PointStamped()
                p.header = scan.header
                p.point.x,p.point.y = self.centroid(c)
                z = do_transform_point(p,tf).point
                # Front corresponds to raw LiDAR angle pi. Never learn visual
                # evidence from a fallback cluster outside the paired person box.
                depth = -p.point.x
                center = math.degrees(self.get_cluster_info(c)[0])
                paired = person and person['left_angle']<=center<=person['right_angle']
                scale = visual_scale(person,depth) if paired else None
                q = Sample(stamp_ns(scan.header.stamp),z.x,z.y,extent(c),scale,
                           self.frame_ns if scale is not None else 0)
                ok,cost,reason = self.identity.check(q)
                label = 'PASS' if ok else 'REJECT'
                self.get_logger().info(f'[V415 ID {label}] range={math.hypot(p.point.x,p.point.y):.3f} points={len(c)} scale={scale if scale is not None else "NA"} {reason}')
                if not ok:
                    self.rejects += 1
                    continue
                self.current[id(c)] = q
                self.penalties[id(c)] = cost
                passed.append(c)
            return passed

        def record_identity(self,cluster):
            q = self.current[id(cluster)]
            self.identity.observe(q)
            self.samples[q.ns] = q
            while len(self.samples)>32:
                self.samples.pop(next(iter(self.samples)))
            if self.recovery_used:
                self.recovery_hits += 1
                self.get_logger().info('[V415 SIDE REACQUIRED] accepted scan; awaiting KF')

    return SimpleNamespace(**locals())


# ── 카메라 입력 및 YOLO 추론 ────────────────────────────────────────
@cache
def _perception_v415():
    """12-21 사본: 카메라 · YOLO를 뺀 인식 역할.

    사람 상자는 PC의 person_detector가 낸 T('/amr/vision_detections')(같은 JSON 형식)를 받고,
    사람 추적(HumanTracking)과 라이다 맞추기(track_loop)는 원본 그대로 돈다.
    """
    import time
    import threading
    import json
    HumanTracking = _human_tracking_v415().HumanTracking
    import rclpy
    from rclpy.node import Node
    from rclpy.signals import SignalHandlerOptions
    from rclpy.executors import SingleThreadedExecutor
    from std_msgs.msg import String
    FIELDS = ('left_angle', 'right_angle', 'height_frac', 'confidence')

    def parse(text):
        """person_detector JSON → (stamp_ns, 원본 perception의 detections 형식). 틀리면 None."""
        try:
            data = json.loads(text)
            stamp = int(data['stamp_ns'])
            out = []
            for d in data['detections']:
                if not isinstance(d['class_name'], str) or not all(
                        math.isfinite(float(d[k])) for k in FIELDS):
                    return None
                out.append({'left_angle': float(d['left_angle']), 'right_angle': float(d['right_angle']),
                            'height_frac': float(d['height_frac']), 'clipped': bool(d.get('clipped', False)),
                            'confidence': float(d['confidence']), 'class_name': d['class_name'],
                            # 12-22 사본: person_detector가 내는 상자 안 가장 가까운 라이다 거리(없으면 None)
                            'distance_m': (float(d['distance_m']) if d.get('distance_m') is not None
                                           and math.isfinite(float(d['distance_m'])) else None)})
            return stamp, out
        except (ValueError, TypeError, KeyError, OverflowError):
            return None

    def main():
        rclpy.init(signal_handler_options=SignalHandlerOptions.NO)
        node = Node("perception_v415")
        executor = SingleThreadedExecutor()
        executor.add_node(node)
        tracker = HumanTracking()
        executor.add_node(tracker)
        stop = threading.Event()
        vision_lock = threading.Lock()
        vision = None

        def on_detections(msg):
            nonlocal vision
            item = parse(msg.data)
            if item is None:
                return
            with vision_lock:
                vision = (time.monotonic(), item[0], item[1])

        node.create_subscription(String, T('/amr/vision_detections'), on_detections, 1)
        spin_thread = threading.Thread(target=executor.spin, daemon=True)
        spin_thread.start()

        def track_loop():
            last_key = None
            last_report = 0.0
            while not stop.is_set() and rclpy.ok():
                with tracker.data_lock:
                    scan, receipt = tracker.scan_data, tracker.last_scan_time
                if scan is None or time.monotonic()-receipt > .25:
                    if time.monotonic()-last_report >= .1:
                        tracker.unavailable("No fresh scan")
                        last_report = time.monotonic()
                    stop.wait(.01)
                    continue
                key = (scan.header.stamp.sec, scan.header.stamp.nanosec)
                if key == last_key:
                    stop.wait(.005)
                    continue
                last_key = key
                with vision_lock:
                    item = vision
                now = time.monotonic()
                scan_ns = key[0]*1000000000+key[1]
                fresh = item is not None and now-item[0] <= .25 and abs(scan_ns-item[1]) <= 150000000
                ds = item[2] if fresh else []
                start = time.monotonic()
                try:
                    tracker.process_fusion(ds, (scan, receipt), vision_fresh=fresh,
                                           frame_ns=item[1] if fresh else 0)
                except Exception as exc:
                    tracker.get_logger().error(f'[TRACK WORKER ERROR] {exc}')
                    stop.set()
                    return
                if now-last_report >= 1:
                    last_report = now
                    tracker.get_logger().info(f'[TRACK LOOP] vision_fresh={fresh} work_ms={(time.monotonic()-start)*1000:.1f}')

        worker = threading.Thread(target=track_loop, daemon=True)
        worker.start()
        print('[V424 PERCEPTION] person boxes from', T('/amr/vision_detections'), flush=True)
        try:
            while rclpy.ok() and not stop.is_set() and worker.is_alive():
                stop.wait(.1)
        except KeyboardInterrupt:
            pass
        finally:
            stop.set()
            worker.join(timeout=1.0)
            executor.shutdown()
            spin_thread.join(timeout=1.0)
            tracker.destroy_node()
            node.destroy_node()
            if rclpy.ok():
                rclpy.shutdown()

    return SimpleNamespace(**locals())


# ── 좌표 변환 ────────────────────────────────────────
@cache
def _coordinate_transform():
    import math
    import time
    from collections import deque

    import rclpy
    from rclpy.node import Node
    from rclpy.time import Time
    from rclpy.duration import Duration

    from geometry_msgs.msg import PointStamped

    from tf2_ros import (
        Buffer,
        TransformListener,
        TransformException
    )

    from tf2_geometry_msgs import do_transform_point


    # ==================================
    # Configuration
    # ==================================

    INPUT_TOPIC = T("/human_tracking/point")
    OUTPUT_TOPIC = T("/human_tracking/point_odom")

    TARGET_FRAME = "odom"

    MAX_POINT_AGE = 0.5

    TF_RETRY_INTERVAL = 0.02
    TF_MAX_WAIT = 0.15

    MAX_QUEUE_SIZE = 10


    class CoordinateTransform(Node):

        def __init__(self):

            super().__init__("coordinate_transform")

            self.tf_buffer = Buffer(
                cache_time=Duration(seconds=10.0)
            )

            self.tf_listener = TransformListener(
                self.tf_buffer,
                self
            )

            self.point_sub = self.create_subscription(
                PointStamped,
                INPUT_TOPIC,
                self.point_callback,
                10
            )

            self.point_pub = self.create_publisher(
                PointStamped,
                OUTPUT_TOPIC,
                10
            )

            # ==============================
            # TF retry queue
            # ==============================

            self.pending_points = deque()

            self.last_published_stamp = -1

            # ==============================
            # Benchmark counters
            # ==============================

            self.received_count = 0
            self.direct_count = 0
            self.recovered_count = 0
            self.timeout_count = 0
            self.stale_count = 0
            self.overflow_count = 0
            self.old_count = 0
            self.invalid_count = 0

            self.retry_timer = self.create_timer(
                TF_RETRY_INTERVAL,
                self.process_queue
            )

            self.stats_timer = self.create_timer(
                5.0,
                self.print_statistics
            )

            self.get_logger().info(
                "[START] Coordinate Transform V3"
            )

            self.get_logger().info(
                f"TF retry interval: "
                f"{TF_RETRY_INTERVAL:.3f}s"
            )

            self.get_logger().info(
                f"TF max wait: {TF_MAX_WAIT:.3f}s"
            )

        # ==================================
        # Receive measurement
        # ==================================

        def point_callback(self, msg):

            self.received_count += 1

            if not msg.header.frame_id:

                self.invalid_count += 1
                return

            stamp = Time.from_msg(msg.header.stamp)

            if stamp.nanoseconds == 0:

                self.invalid_count += 1
                return

            age = (
                self.get_clock().now() - stamp
            ).nanoseconds / 1e9

            if age > MAX_POINT_AGE or age < -0.05:

                self.stale_count += 1

                self.get_logger().warn(
                    f"[STALE POINT] Age={age:.3f}s"
                )

                return

            if stamp.nanoseconds <= self.last_published_stamp:

                self.old_count += 1
                return

            if len(self.pending_points) >= MAX_QUEUE_SIZE:

                self.pending_points.popleft()
                self.overflow_count += 1

            self.pending_points.append({
                "msg": msg,
                "stamp": stamp,
                "arrival": time.monotonic(),
                "retried": False
            })

            # Preserve measurement order
            self.pending_points = deque(
                sorted(
                    self.pending_points,
                    key=lambda item:
                        item["stamp"].nanoseconds
                )
            )

            self.process_queue()

        # ==================================
        # Non-blocking TF retry
        # ==================================

        def process_queue(self):

            while self.pending_points:

                item = self.pending_points[0]

                msg = item["msg"]
                stamp = item["stamp"]

                wait = (
                    time.monotonic() - item["arrival"]
                )

                age = (
                    self.get_clock().now() - stamp
                ).nanoseconds / 1e9

                # Reject duplicate or old measurements

                if stamp.nanoseconds <= self.last_published_stamp:

                    self.pending_points.popleft()
                    self.old_count += 1
                    continue

                # Reject stale measurements

                if age > MAX_POINT_AGE or age < -0.05:

                    self.pending_points.popleft()
                    self.stale_count += 1

                    self.get_logger().warn(
                        f"[STALE POINT] "
                        f"Age={age:.3f}s"
                    )

                    continue

                # Bounded retry timeout

                if wait > TF_MAX_WAIT:

                    self.pending_points.popleft()
                    self.timeout_count += 1

                    self.get_logger().warn(
                        f"[TF TIMEOUT] "
                        f"Wait={wait:.3f}s | "
                        f"Age={age:.3f}s"
                    )

                    continue

                # Lookup transform at measurement time

                try:

                    transform = (
                        self.tf_buffer.lookup_transform(
                            TARGET_FRAME,
                            msg.header.frame_id,
                            stamp
                        )
                    )

                    point_odom = do_transform_point(
                        msg,
                        transform
                    )

                except TransformException as e:

                    if not item["retried"]:

                        self.get_logger().warn(
                            f"[TF WAIT] "
                            f"Age={age:.3f}s | "
                            f"{e}"
                        )

                    item["retried"] = True

                    # Wait for the next timer callback.
                    # Do not block the ROS executor.

                    return

                # ==============================
                # Successful transformation
                # ==============================

                self.pending_points.popleft()

                point_odom.header.stamp = msg.header.stamp
                point_odom.header.frame_id = TARGET_FRAME

                if not all(
                    math.isfinite(v)
                    for v in (
                        point_odom.point.x,
                        point_odom.point.y,
                        point_odom.point.z
                    )
                ):

                    self.invalid_count += 1
                    continue

                self.last_published_stamp = stamp.nanoseconds

                self.point_pub.publish(point_odom)

                if item["retried"]:

                    self.recovered_count += 1

                    self.get_logger().info(
                        f"[TF RECOVERED] "
                        f"Wait={wait:.3f}s | "
                        f"Age={age:.3f}s"
                    )

                else:

                    self.direct_count += 1

                self.get_logger().info(
                    f"[TRANSFORM] "
                    f"Source={msg.header.frame_id} | "
                    f"Raw X={msg.point.x:+.3f} | "
                    f"Raw Y={msg.point.y:+.3f} | "
                    f"Odom X={point_odom.point.x:+.3f} | "
                    f"Odom Y={point_odom.point.y:+.3f} | "
                    f"Age={age:.3f}s | "
                    f"Wait={wait:.3f}s"
                )

        # ==================================
        # Benchmark statistics
        # ==================================

        def print_statistics(self):

            published = (
                self.direct_count +
                self.recovered_count
            )

            success_rate = (
                100.0 * published /
                self.received_count
                if self.received_count > 0
                else 0.0
            )

            self.get_logger().info(
                f"[TF STATS] "
                f"Received={self.received_count} | "
                f"Direct={self.direct_count} | "
                f"Recovered={self.recovered_count} | "
                f"Timeout={self.timeout_count} | "
                f"Stale={self.stale_count} | "
                f"Overflow={self.overflow_count} | "
                f"Old={self.old_count} | "
                f"Invalid={self.invalid_count} | "
                f"Pending={len(self.pending_points)} | "
                f"Success={success_rate:.2f}%"
            )


    def main(args=None):

        rclpy.init(args=args)

        node = CoordinateTransform()

        try:

            rclpy.spin(node)

        except KeyboardInterrupt:

            pass

        finally:

            node.print_statistics()
            node.destroy_node()

            if rclpy.ok():

                rclpy.shutdown()

    return SimpleNamespace(**locals())


# ── 칼만 필터 ────────────────────────────────────────
@cache
def _kalman_tracker():
    import math
    import time
    import numpy as np
    import rclpy
    from rclpy.node import Node
    from geometry_msgs.msg import PointStamped
    from nav_msgs.msg import Odometry
    from std_msgs.msg import Bool

    INPUT_TOPIC = T('/human_tracking/point_odom')
    STATE_TOPIC = T('/human_tracking/state')
    VALID_TOPIC = T('/human_tracking/valid')
    FRAME = 'odom'
    MEASUREMENT_STD = 0.01       # m, provisional
    ACCEL_STD = 0.15             # m/s^2, provisional
    INITIAL_VELOCITY_STD = 0.20  # m/s
    MAX_AGE = 0.5                # s
    RESET_GAP = 0.5              # s
    MIN_SAMPLES = 5
    MIN_DURATION = 0.3          # s
    GATE = 9.21                  # 2D innovation squared Mahalanobis threshold

    class CVKalman:
        def __init__(self):
            self.x = None
            self.P = None
            self.stamp = None
            self.start = None
            self.samples = 0
            self.H = np.array([[1.,0.,0.,0.],[0.,1.,0.,0.]])
            self.R = np.eye(2) * MEASUREMENT_STD**2

        def initialize(self, z, stamp):
            self.x = np.array([z[0], z[1], 0., 0.])
            self.P = np.diag([MEASUREMENT_STD**2]*2 + [INITIAL_VELOCITY_STD**2]*2)
            self.stamp = self.start = stamp
            self.samples = 1

        def update(self, z, stamp):
            if self.x is None:
                self.initialize(z, stamp)
                return 'INIT', 0., 0.
            dt = (stamp - self.stamp) * 1e-9
            if dt <= 0:
                return 'OLD', dt, 0.
            if dt > RESET_GAP:
                self.initialize(z, stamp)
                return 'RESET', dt, 0.
            F = np.eye(4)
            F[0,2] = F[1,3] = dt
            G = np.array([[dt*dt/2,0.],[0.,dt*dt/2],[dt,0.],[0.,dt]])
            Q = ACCEL_STD**2 * (G @ G.T)
            xp = F @ self.x
            Pp = F @ self.P @ F.T + Q
            residual = z - self.H @ xp
            S = self.H @ Pp @ self.H.T + self.R
            d2 = float(residual @ np.linalg.solve(S, residual))
            if d2 > GATE:
                # Keep last accepted state and timestamp; do not publish rejected data.
                return 'REJECT', dt, d2
            K = np.linalg.solve(S, self.H @ Pp).T
            self.x = xp + K @ residual
            A = np.eye(4) - K @ self.H
            self.P = A @ Pp @ A.T + K @ self.R @ K.T
            self.P = (self.P + self.P.T) / 2
            self.stamp = stamp
            self.samples += 1
            return 'UPDATE', dt, d2

        @property
        def ready(self):
            return self.samples >= MIN_SAMPLES and (self.stamp-self.start)*1e-9 >= MIN_DURATION

    class KalmanTracker(Node):
        def __init__(self):
            super().__init__('kalman_tracker')
            self.kf = CVKalman()
            self.last_received = None
            self.valid = False
            self.sub = self.create_subscription(PointStamped, INPUT_TOPIC, self.callback, 10)
            self.pub = self.create_publisher(Odometry, STATE_TOPIC, 10)
            self.valid_pub = self.create_publisher(Bool, VALID_TOPIC, 10)
            self.timer = self.create_timer(0.05, self.watchdog)
            self.get_logger().info(f'[START] {INPUT_TOPIC} -> {STATE_TOPIC}')

        def set_valid(self, value):
            self.valid = value
            self.valid_pub.publish(Bool(data=value))

        def watchdog(self):
            now = self.get_clock().now().nanoseconds
            if self.kf.stamp is not None and (self.last_received is None or
                    time.monotonic()-self.last_received > RESET_GAP or
                    (now-self.kf.stamp)*1e-9 > MAX_AGE or now < self.kf.stamp):
                self.get_logger().warn('[TRACK LOST] Reset filter')
                self.kf = CVKalman()
                self.last_received = None
                self.valid = False
            self.set_valid(self.valid)

        def callback(self, msg):
            stamp = msg.header.stamp.sec*10**9 + msg.header.stamp.nanosec
            age = (self.get_clock().now().nanoseconds-stamp)*1e-9
            z = np.array([msg.point.x, msg.point.y], dtype=float)
            if msg.header.frame_id != FRAME or stamp <= 0 or not np.all(np.isfinite(z)) or not -0.05 <= age <= MAX_AGE:
                self.get_logger().warn(f'[INVALID POINT] frame={msg.header.frame_id} age={age:.3f}s', throttle_duration_sec=1.0)
                self.set_valid(False)
                return
            status, dt, d2 = self.kf.update(z, stamp)
            if status in ('OLD', 'REJECT'):
                self.get_logger().warn(f'[{status}] dt={dt:.3f}s d2={d2:.2f}', throttle_duration_sec=0.5)
                if status == 'REJECT':
                    self.set_valid(False)
                return
            self.last_received = time.monotonic()
            x,y,vx,vy = self.kf.x
            speed = math.hypot(vx,vy)
            ready = self.kf.ready
            self.get_logger().info(f'[KF {status}] dt={dt:.3f}s | Raw=({z[0]:+.3f},{z[1]:+.3f}) | Est=({x:+.3f},{y:+.3f}) m | Vx={vx:+.3f} Vy={vy:+.3f} m/s | Speed={speed:.3f} m/s | Age={age:.3f}s | N={self.kf.samples} | Valid={ready}')
            if not ready:
                self.set_valid(False)
                return
            out = Odometry()
            out.header = msg.header
            # A virtual object frame aligned with odom, not the object's physical heading.
            out.child_frame_id = 'tracked_person'
            out.pose.pose.position.x = float(x)
            out.pose.pose.position.y = float(y)
            out.pose.pose.orientation.w = 1.0
            out.twist.twist.linear.x = float(vx)
            out.twist.twist.linear.y = float(vy)
            for covariance, block in ((out.pose.covariance,self.kf.P[:2,:2]), (out.twist.covariance,self.kf.P[2:,2:])):
                for i in range(6):
                    covariance[i*6+i] = 1e6
                for i in range(2):
                    for j in range(2):
                        covariance[i*6+j] = float(block[i,j])
            self.pub.publish(out)
            self.set_valid(True)

    def main(args=None):
        rclpy.init(args=args)
        node = KalmanTracker()
        try:
            rclpy.spin(node)
        except KeyboardInterrupt:
            pass
        finally:
            node.destroy_node()
            if rclpy.ok():
                rclpy.shutdown()

    return SimpleNamespace(**locals())


# ── 등속 미래 궤적 예측 ────────────────────────────────────────
@cache
def _trajectory_predictor_v416():
    import math
    import rclpy
    from rclpy.node import Node
    from rclpy.time import Time
    from rclpy.duration import Duration
    from nav_msgs.msg import Odometry, Path
    from geometry_msgs.msg import PoseStamped
    from std_msgs.msg import Bool

    HORIZON = 2.0
    STEP = 0.1
    MAX_AGE = 0.3
    STATE_TOPIC = T('/human_tracking/state')
    VALID_TOPIC = T('/human_tracking/valid')
    PATH_TOPIC = T('/human_tracking/predicted_path')
    PRED_VALID_TOPIC = T('/human_tracking/prediction_valid')


    def predict(x, y, vx, vy, age):
        return [(x + vx * (age + i * STEP), y + vy * (age + i * STEP))
                for i in range(round(HORIZON / STEP) + 1)]


    class TrajectoryPredictor(Node):
        def __init__(self):
            super().__init__('trajectory_predictor')
            self.state = None
            self.valid = False
            self.valid_time = None
            self.active = False
            self.create_subscription(Odometry, STATE_TOPIC, self.on_state, 10)
            self.create_subscription(Bool, VALID_TOPIC, self.on_valid, 10)
            self.path_pub = self.create_publisher(Path, PATH_TOPIC, 10)
            self.valid_pub = self.create_publisher(Bool, PRED_VALID_TOPIC, 10)
            self.create_timer(.05, self.check_age)
            self.get_logger().info(f'[START V4.16] CV measurement-anchored horizon={HORIZON}s step={STEP}s')

        def on_state(self, msg):
            self.state = msg
            if self.valid:
                self.tick()

        def check_age(self):
            # Invalidate on timeouts without repeating a past path on every tick.
            if not self.active:
                return
            now = self.get_clock().now()
            if (self.state is None or self.valid_time is None or not self.valid or
                    not 0 <= (now-Time.from_msg(self.state.header.stamp)).nanoseconds/1e9 <= MAX_AGE or
                    not 0 <= (now-self.valid_time).nanoseconds/1e9 <= MAX_AGE):
                self.invalidate()

        def on_valid(self, msg):
            self.valid = msg.data
            self.valid_time = self.get_clock().now()
            if self.valid and not self.active and self.state is not None:
                self.tick()
            if not self.valid:
                self.state = None
                self.invalidate()

        def invalidate(self):
            self.valid_pub.publish(Bool(data=False))
            path = Path()
            path.header.frame_id = 'odom'
            path.header.stamp = self.get_clock().now().to_msg()
            self.path_pub.publish(path)
            if self.active:
                self.get_logger().warn('[PREDICTION LOST] Empty path published')
            self.active = False

        def tick(self):
            now = self.get_clock().now()
            msg = self.state
            if not self.valid or msg is None or self.valid_time is None:
                self.invalidate()
                return
            age = (now - Time.from_msg(msg.header.stamp)).nanoseconds / 1e9
            valid_age = (now - self.valid_time).nanoseconds / 1e9
            x, y = msg.pose.pose.position.x, msg.pose.pose.position.y
            vx, vy = msg.twist.twist.linear.x, msg.twist.twist.linear.y
            if (msg.header.frame_id != 'odom' or msg.child_frame_id != 'tracked_person'
                    or not 0 <= age <= MAX_AGE or not 0 <= valid_age <= MAX_AGE
                    or not all(math.isfinite(v) for v in (x, y, vx, vy))):
                self.invalidate()
                return
            points = predict(x, y, vx, vy, 0.0)
            path = Path()
            path.header.frame_id = 'odom'
            path.header.stamp = msg.header.stamp
            for i, (px, py) in enumerate(points):
                pose = PoseStamped()
                pose.header.frame_id = 'odom'
                pose.header.stamp = (Time.from_msg(msg.header.stamp) + Duration(seconds=i * STEP)).to_msg()
                pose.pose.position.x = px
                pose.pose.position.y = py
                pose.pose.orientation.w = 1.0
                path.poses.append(pose)
            self.path_pub.publish(path)
            self.valid_pub.publish(Bool(data=True))
            self.active = True
            self.get_logger().info(
                f'[CV] Age={age:.3f}s | V=({vx:+.3f},{vy:+.3f}) m/s | '
                f'AtMeasurement=({points[0][0]:+.3f},{points[0][1]:+.3f}) | '
                f'1s=({points[10][0]:+.3f},{points[10][1]:+.3f}) | '
                f'2s=({points[-1][0]:+.3f},{points[-1][1]:+.3f}) | '
                f'Points={len(points)} | Valid=True')


    def main(args=None):
        rclpy.init(args=args)
        node = TrajectoryPredictor()
        try:
            rclpy.spin(node)
        except KeyboardInterrupt:
            pass
        finally:
            node.destroy_node()
            if rclpy.ok():
                rclpy.shutdown()

    return SimpleNamespace(**locals())


# ── 예측 궤적 충돌 판단 ────────────────────────────────────────
@cache
def _collision_predictor():
    import math
    import time
    import json
    import rclpy
    from rclpy.node import Node
    from nav_msgs.msg import Odometry, Path
    from std_msgs.msg import Bool, String

    HORIZON=2.0
    STEP=0.1
    RADIUS=math.hypot(0.11,0.12)/2+0.03+0.05

    def risk(robot, path, radius=RADIUS):
        # Piecewise linear relative motion; exact closest approach and entry per segment.
        best=float('inf'); tcpa=0.; ttc=None
        for i in range(len(path)-1):
            a=tuple(path[i][j]-robot[i][j] for j in range(2))
            b=tuple(path[i+1][j]-robot[i+1][j]-a[j] for j in range(2))
            aa=sum(v*v for v in b); ab=sum(a[j]*b[j] for j in range(2)); c=sum(v*v for v in a)-radius**2
            u=max(0.,min(1.,-ab/aa)) if aa>1e-12 else 0.
            d=math.hypot(*(a[j]+u*b[j] for j in range(2)))
            if d<best: best=d; tcpa=(i+u)*STEP
            if ttc is None:
                if c<=0: ttc=i*STEP
                elif aa>1e-12 and ab*ab-aa*c>=0:
                    root=(-ab-math.sqrt(ab*ab-aa*c))/aa
                    if 0<=root<=1: ttc=(i+root)*STEP
        return ttc,tcpa,best

    class CollisionPredictor(Node):
        def __init__(self):
            super().__init__('collision_predictor')
            self.data={}
            for typ,topic,key in [(Odometry,T('/odom'),'odom'),(Odometry,T('/human_tracking/state'),'state'),(Path,T('/human_tracking/predicted_path'),'path'),(Bool,T('/human_tracking/prediction_valid'),'valid'),(Bool,T('/human_tracking/valid'),'track')]:
                self.create_subscription(typ,topic,lambda m,k=key:self.store(k,m),10)
            self.pub=self.create_publisher(String,T('/human_tracking/collision_risk'),10)
            self.create_timer(STEP,self.tick)
        def store(self,k,m):
            self.data[k]=(m,time.monotonic())
            if k in ('valid','track') and not m.data: self.data.pop('path',None)
        def emit(self,result):
            self.pub.publish(String(data=json.dumps(result,allow_nan=False)))
            self.get_logger().info('[RISK] '+json.dumps(result),throttle_duration_sec=0.2)
        def tick(self):
            now=self.get_clock().now().nanoseconds
            def age(m): return (now-m.header.stamp.sec*10**9-m.header.stamp.nanosec)*1e-9
            try:
                o,s,p,v,t=[self.data[k][0] for k in ('odom','state','path','valid','track')]
                if not v.data or not t.data or any(time.monotonic()-self.data[k][1]>0.3 for k in ('odom','path','valid','track')): raise ValueError('stale or invalid input')
                odom_age = age(o)
                state_age = age(s)
                path_age = age(p)

                if not (-0.030 <= odom_age <= 0.3
                        and 0 <= state_age <= 0.5
                        and 0 <= path_age <= 0.3):

                    raise ValueError(
                        f'stale timestamp | '
                        f'odom={odom_age:+.4f}s | '
                        f'state={state_age:+.4f}s | '
                        f'path={path_age:+.4f}s'
                    )
                if any(m.header.frame_id!='odom' for m in (o,s,p)) or len(p.poses)!=21: raise ValueError('frame or path mismatch')
                q=o.pose.pose.orientation; yaw=math.atan2(2*(q.w*q.z+q.x*q.y),1-2*(q.y*q.y+q.z*q.z))
                x=o.pose.pose.position.x; y=o.pose.pose.position.y; speed=o.twist.twist.linear.x; w=o.twist.twist.angular.z
                vx=s.twist.twist.linear.x; vy=s.twist.twist.linear.y
                if not all(map(math.isfinite,(x,y,yaw,speed,w,vx,vy))): raise ValueError('nonfinite state')
                robot=[]; obj=[]
                # Align both trajectories to the current calculation time.
                for i in range(21):
                    dt=max(0.0, odom_age)+i*STEP
                    if abs(w)<1e-6: rx=x+speed*dt*math.cos(yaw); ry=y+speed*dt*math.sin(yaw)
                    else: rx=x+speed/w*(math.sin(yaw+w*dt)-math.sin(yaw)); ry=y-speed/w*(math.cos(yaw+w*dt)-math.cos(yaw))
                    robot.append((rx,ry))
                    pt=p.poses[i].pose.position
                    # Shift the CV path using its own slope, not a potentially newer state velocity.
                    first=p.poses[0].pose.position; last=p.poses[-1].pose.position
                    obj.append((pt.x+(last.x-first.x)/HORIZON*age(p),pt.y+(last.y-first.y)/HORIZON*age(p)))
                if not all(math.isfinite(z) for point in robot+obj for z in point): raise ValueError('nonfinite path')
                ttc,tcpa,dcpa=risk(robot,obj)
                self.emit(dict(valid=True,risk='COLLISION' if ttc is not None else 'NO_COLLISION_IN_HORIZON',ttc=ttc,tcpa=round(tcpa,3),dcpa=round(dcpa,4),radius=round(RADIUS,4),horizon=HORIZON,stamp_ns=now))
            except (KeyError,ValueError) as e:
                self.emit(dict(valid=False,risk='UNKNOWN',reason=str(e),stamp_ns=now))

    def main():
        rclpy.init(); node=CollisionPredictor()
        try: rclpy.spin(node)
        except KeyboardInterrupt: pass
        finally:
            node.destroy_node()
            if rclpy.ok(): rclpy.shutdown()

    return SimpleNamespace(**locals())


# ── 충돌 시간 계산 ────────────────────────────────────────
@cache
def _predictive_geometry():
    """Pure geometry: conservative circular dynamic clearance, 2s CV horizon."""
    import math
    import numpy as np
    RADIUS=math.hypot(.11,.12)/2+.03+.05

    def collision_time(ego, points, age, deg=0., travel=0., k=0., command=None):
        x,y,yaw=ego
        if not all(math.isfinite(v) for v in (x,y,yaw,age,deg,travel,k)) or not 0<=age<2:
            return 0.
        pts=np.asarray(points,dtype=float)
        if pts.shape!=(21,2) or not np.isfinite(pts).all(): return 0.
        horizon=2-age
        times=np.linspace(0,horizon,max(1,math.ceil(horizon/.05))+1)
        previous=None
        for t in times:
            if command is not None:
                v,w=command
                h=w*t
                dx,dy=(v*t,0.) if abs(w)<1e-9 else (v/w*math.sin(h),v/w*(1-math.cos(h)))
            elif k:
                d=min(abs(travel),t*min(.03,.35/abs(k)))
                dx,dy=math.sin(k*d)/k,(1-math.cos(k*d))/k
            else:
                h=math.radians(deg)
                turn=abs(h)/.35
                d=math.copysign(min(abs(travel),max(0,t-turn)*.05),travel)
                dx,dy=d*math.cos(h),d*math.sin(h)
            ex=x+math.cos(yaw)*dx-math.sin(yaw)*dy
            ey=y+math.sin(yaw)*dx+math.cos(yaw)*dy
            j=min(19,int((t+age)/.1)); u=min(1.,max(0.,(t+age)/.1-j))
            rel=pts[j]*(1-u)+pts[j+1]*u-np.array([ex,ey])
            if np.dot(rel,rel)<=RADIUS**2: return float(t)
            if previous is not None:
                a,ta=previous; b=rel-a; aa=float(b@b); ab=float(a@b); c=float(a@a)-RADIUS**2
                disc=ab*ab-aa*c
                if aa>1e-12 and disc>=0:
                    root=(-ab-math.sqrt(disc))/aa
                    if 0<=root<=1:return float(ta+root*(t-ta))
            previous=rel,t
        return None

    return SimpleNamespace(**locals())


# ── 측면 회피 후보 평가 ────────────────────────────────────────
@cache
def _side_geometry_v48():
    """Short-horizon motion evaluation in odom coordinates (ROS independent)."""
    import math
    import numpy as np
    RADIUS = _predictive_geometry().RADIUS

    def evaluate(ego, pts, age, v, w, duration):
        if not 0 <= age <= .3 or duration > 2-age or duration < 0:
            return None
        pts=np.asarray(pts,dtype=float)
        if pts.shape != (21,2) or not np.isfinite(pts).all(): return None
        x,y,h=ego
        ts=np.linspace(0,2-age,41)
        t=np.minimum(ts,duration)
        dx=v*t if abs(w)<1e-9 else v/w*np.sin(w*t)
        dy=np.zeros_like(t) if abs(w)<1e-9 else v/w*(1-np.cos(w*t))
        ex=x+math.cos(h)*dx-math.sin(h)*dy
        ey=y+math.sin(h)*dx+math.cos(h)*dy
        p=np.column_stack([np.interp(ts+age,np.arange(21)*.1,pts[:,j]) for j in (0,1)])
        rel=p-np.column_stack([ex,ey]); a=rel[:-1]; b=np.diff(rel,axis=0)
        u=np.clip(-np.sum(a*b,axis=1)/np.maximum(np.sum(b*b,axis=1),1e-12),0,1)
        minimum=float(np.min(np.linalg.norm(a+u[:,None]*b,axis=1)))
        return minimum,(float(ex[-1]),float(ey[-1]),h+w*duration)

    return SimpleNamespace(**locals())


# ── 회피 방향 전환 확인 ────────────────────────────────────────
@cache
def _side_policy424():
    """Select among already checked primitives, and debounce changes using KF timestamps."""
    from typing import NamedTuple

    SWITCH_COST = .03      # existing score penalty for changing the goal side
    NEAR_TIE = .003        # small score tolerance, only with equal or better clearance
    MIN_SAMPLES = 3
    MIN_SPAN_NS = 150_000_000
    MAX_GAP_NS = 250_000_000


    class Candidate(NamedTuple):
        score: float
        v: float
        w: float
        side: int
        margin: float
        longitudinal: float
        lateral: float
        full_margin: float


    def direction(w):
        return int(w > 0) - int(w < 0)


    def select_candidate(candidates):
        """For near ties, prefer less turning at the same speed and goal side."""
        if not candidates:
            return None
        best = max(candidates)
        # No opposite steering or reduction in either predicted minimum distance.
        options = [c for c in candidates
                   if c.side == best.side and c.v == best.v and c.w * best.w >= 0
                   and c.score >= best.score - NEAR_TIE
                   and c.margin >= best.margin and c.full_margin >= best.full_margin]
        return max(options, key=lambda c: (-abs(c.w), c))


    class ChangeGate:
        def __init__(self):
            self.reset()

        def reset(self):
            self.key = None
            self.start = self.last = None
            self.count = 0

        def allow(self, current_side, last_turn, side, w, epoch, stamp):
            # Only nonzero turns have a direction. A brief straight segment must
            # not erase the previous turn and silently bypass reversal checks.
            turn = direction(w)
            if not ((current_side and current_side != side) or (last_turn * turn < 0)):
                self.reset()
                return True
            if not epoch or not stamp or stamp < epoch:
                self.reset()
                return False
            key = (epoch, current_side, last_turn, side, turn)
            if (self.key != key or stamp < self.last or stamp-self.last > MAX_GAP_NS):
                self.reset()
                self.key = key
                self.start = stamp
            if self.last != stamp:
                self.last = stamp
                self.count += 1
            return self.count >= MIN_SAMPLES and stamp-self.start >= MIN_SPAN_NS

    return SimpleNamespace(**locals())


# ── 10cm 직진 및 완료 판정 ────────────────────────────────────────
@cache
def _finish424():
    """Single-target finishing manoeuvre. SI units, no ROS dependencies."""
    import math
    evaluate = _side_geometry_v48().evaluate
    RADIUS = _side_geometry_v48().RADIUS

    ANGLE = 45.0  # 12-22 사본: 원본 60.0. 카메라 시야(약 ±30°) 밖에서 추적을 잃기 전에 완료 문을 통과하게(사용자 결정)
    DIST = .100
    SPEED = .050
    FRONT_GAP = .150
    DWELL = .300
    BUFFER = .015  # extra lateral and rear allowance
    TIMEOUT = DIST / SPEED + .60  # 2.60 s, unchanged startup allowance

    def relative(pose, xy):
        x, y, yaw = pose[:3]
        dx, dy = xy[0]-x, xy[1]-y
        c, s = math.cos(yaw), math.sin(yaw)
        return c*dx+s*dy, -s*dx+c*dy

    def final_clearance(ego, pts, age):
        """Check the whole commanded straight, including the age of the CV path."""
        if not 0 <= age <= .30:
            return None
        duration = DIST / SPEED
        available = 2.0 - age
        result = evaluate(ego, pts, age, SPEED, 0., min(duration, available))
        if result is None or duration <= available:
            return result
        # The existing 21 samples end 2s after the measurement. Continue only
        # the last CV segment to 2s after the decision (at most another 0.30s).
        gap = duration - available
        x, y, h = result[1]
        vx, vy = SPEED*math.cos(h), SPEED*math.sin(h)
        rx, ry = float(pts[-1][0])-x, float(pts[-1][1])-y
        ux = (float(pts[-1][0])-float(pts[-2][0]))/.1 - vx
        uy = (float(pts[-1][1])-float(pts[-2][1]))/.1 - vy
        if not all(map(math.isfinite, (rx,ry,ux,uy))):
            return None
        t = min(gap, max(0., -(rx*ux+ry*uy)/max(ux*ux+uy*uy,1e-12)))
        closest = math.hypot(rx+t*ux, ry+t*uy)
        return min(result[0],closest), (x+gap*vx,y+gap*vy,h)

    def predict(pose, path, now):
        if path is None:
            return False, 'missing_path'
        pts, age, receipt = path
        age += now-receipt
        if not 0 <= age <= .30:
            return False, 'path_age'
        k = age*10
        i = int(k)
        point = pts[i] + (k-i)*(pts[i+1]-pts[i])
        x, y = relative(pose, point)
        angle = abs(math.degrees(math.atan2(y, x)))
        if not angle >= ANGLE-1e-9:
            return False, f'angle={angle:.1f}'
        result = final_clearance(pose[:3], pts, age)
        if result is None or not result[0] > RADIUS+.01:
            return False, 'predicted_clearance'
        return True, f'angle={angle:.1f} dmin={result[0]:.3f}'

    def clearance(points, length, width, brake, remaining):
        """Base-centred rectangular body swept along +X. Include both side strips."""
        if not points:
            return 'scan_empty'
        front = length/2
        edge = width/2 + BUFFER
        for x, y in points:
            if not math.isfinite(x+y):
                return 'nonfinite_point'
            if abs(y) <= edge and x >= -front-BUFFER:
                if x <= front+remaining+brake:
                    return 'swept_body'
                if x < front+FRONT_GAP:
                    return 'front_gap'
        return ''

    def scan_ok(scan):
        if scan is None or scan.header.frame_id != 'rplidar_link':
            return False
        if not (all(math.isfinite(v) for v in (scan.angle_min, scan.angle_increment,
                                                scan.range_min, scan.range_max))
                and 0 <= scan.range_min <= .06 and scan.range_max >= .30
                and math.radians(350) <= abs(scan.angle_increment)*len(scan.ranges) <= math.radians(370)
                and 0 < abs(scan.angle_increment) <= math.radians(1.1)):
            return False
        # Pi yaw mount. Reject missing front-sector coverage. +inf = no return.
        seen_front = False
        for i, r in enumerate(scan.ranges):
            if math.cos(scan.angle_min+i*scan.angle_increment) > 0:
                continue
            if r == math.inf:
                continue
            if not math.isfinite(r) or not scan.range_min <= r <= scan.range_max:
                return False
            seen_front = True
        return seen_front

    class Dwell:
        def __init__(self):
            self.reset()

        def reset(self):
            self.first = self.last = None

        def update(self, now, scan_ns, path_ns):
            row = now, scan_ns, path_ns
            if self.last is not None:
                gaps = [a-b for a,b in zip(row,self.last)]
                if min(gaps)<0 or gaps[0]>.18 or max(gaps[1:])>200_000_000:
                    self.reset()
            if self.first is None:
                self.first = row
            self.last = row
            return (now-self.first[0] >= DWELL-1e-9 and
                    min(scan_ns-self.first[1],path_ns-self.first[2]) >= round(DWELL*1e9))

    class Straight:
        def __init__(self, pose, stamp, now):
            self.origin = pose[:3]
            self.start = now
            self.last = (stamp, 0., 0.)
            self.progress = 0.

        def step(self, pose, stamp, now):
            """Return RUN/DONE or a latched-by-caller failure reason."""
            x, y = relative(self.origin, pose)
            dh = pose[2]-self.origin[2]
            old, px, py = self.last
            dt = (stamp-old)*1e-9
            if not all(map(math.isfinite, (x,y,dh,dt))) or not 0 <= dt <= .25:
                return 'invalid_odom'
            if math.hypot(x-px,y-py) > .10*dt+.003:
                return 'odom_jump'
            if abs(math.atan2(math.sin(dh),math.cos(dh))) > math.radians(5) or abs(y)>.008 or x<-.003:
                return 'off_axis'
            if not 0 <= now-self.start <= TIMEOUT:
                return 'final_timeout'
            self.last = stamp, x, y
            self.progress = x
            return 'DONE' if x >= DIST-1e-9 else 'RUN'

    return SimpleNamespace(**locals())


# ── 직진 통과 판정 ────────────────────────────────────────
@cache
def _crossing424():
    """Evidence for a lateral exit during the original straight-ahead plan.

    All distances are SI. The trajectory is anchored at the observation stamp,
    not the control tick. Never infer a departure from a lost detection.
    """
    import math
    final_clearance = _finish424().final_clearance
    relative = _finish424().relative
    RADIUS = _side_geometry_v48().RADIUS

    # Half width 0.055 + target radius 0.030 + clearance 0.050 + buffer 0.015.
    EXIT_Y = .150
    OUTWARD = .010
    MAX_X = .50
    MAX_GAP_NS = 250_000_000
    MIN_SPAN_NS = 150_000_000
    MAX_HEADING = math.radians(5)


    def intrusion(points, front):
        # Watch for returns entering an expanded corridor even after the handoff.
        return not points or any(-front <= x <= front+.15 and abs(y)<=.11
                                 for x,y in points)


    class ExitEvidence:
        def __init__(self):
            self.reset()

        def reset(self):
            self.epoch = self.origin = self.last = self.inside = None
            self.side = None

        def check(self, pose, path, now, stamp, epoch):
            if not path or not stamp or not epoch:
                self.reset()
                return False, 'missing_path'
            pts, initial_age, receipt = path
            age = initial_age + now-receipt
            if (not 0 <= age <= .30 or len(pts)!=21 or
                    not all(math.isfinite(a) for p in pts for a in p)):
                self.reset()
                return False, 'invalid_path'
            if self.epoch != epoch:
                self.reset()
            if self.last is not None:
                gap = stamp-self.last[0]
                if gap < 0 or gap > MAX_GAP_NS:
                    self.reset()
                elif gap and math.dist(pts[0], self.last[1]) > .04:
                    self.reset()
                    return False, 'position_jump'
            if self.origin is None:
                self.origin, self.epoch = tuple(pose[:3]), epoch
            dh = pose[2]-self.origin[2]
            if abs(math.atan2(math.sin(dh),math.cos(dh)))>MAX_HEADING:
                self.reset()
                return False, 'heading_change'
            x,y = relative(pose,pts[0])
            # Measure lateral movement in the same odom-fixed axes throughout.
            _, fixed_y = relative(self.origin,pts[0])
            if not (0 < x <= MAX_X):
                self.reset()
                return False, 'not_in_front'
            if self.last is None or stamp > self.last[0]:
                self.last = (stamp,tuple(pts[0]))
                if abs(y) < EXIT_Y and abs(fixed_y) < EXIT_Y:
                    if self.inside is None or self.side is not None or abs(fixed_y)<abs(self.inside[1]):
                        self.inside = stamp,fixed_y
                    self.side = None
            if self.inside is None:
                return False, 'no_corridor_history'
            side = 1 if y>0 else -1
            if min(abs(y), side*fixed_y)<EXIT_Y:
                return False, f'inside y={y:.3f}'
            if (stamp-self.inside[0]<MIN_SPAN_NS or
                    side*(fixed_y-self.inside[1])<OUTWARD):
                return False, 'insufficient_outward_motion'
            if self.side is not None and side!=self.side:
                self.reset()
                return False, 'side_changed'
            # Reject a return towards the lane, including the interval from
            # the measurement stamp to now. CV and piecewise linear paths.
            lateral = [side*relative(pose,p)[1] for p in pts]
            if min(lateral)<EXIT_Y or lateral[-1]<lateral[0]-1e-6:
                return False, 'predicted_return'
            result = final_clearance(pose[:3],pts,age)
            if result is None or result[0]<=RADIUS+.01:
                return False, 'predicted_clearance'
            self.side = side
            return True, f'y={y:+.3f} dmin={result[0]:.3f}'

    return SimpleNamespace(**locals())


# ── 기본 센서퓨전과 차체 통과 검사 ────────────────────────────────────────
@cache
def _planner_v43():
    import sys
    import math
    import time
    import os
    import threading
    import typing_extensions
    from pathlib import Path
    from nav_msgs.msg import Path as RosPath
    from std_msgs.msg import Bool
    collision_time = _predictive_geometry().collision_time
    from nav_msgs.msg import Odometry
    from rclpy.signals import SignalHandlerOptions
    from rclpy.executors import SingleThreadedExecutor

    import numpy as np
    import rclpy
    import json
    from std_msgs.msg import String
    from rclpy.node import Node
    from std_msgs.msg import Float32
    from sensor_msgs.msg import LaserScan
    from geometry_msgs.msg import PointStamped, Twist
    from rclpy.qos import qos_profile_sensor_data


    # ==========================================
    # 3. 설정
    # ==========================================

    PORT = int(os.getenv("AMR_CAMERA_PORT", "4002"))
    CAMERA_HFOV_DEG = 62.0
    #MODEL_PATH = "/home/ane/pinky_pro/amr/runs/yolo11n_person_amr_cart/weights/best.pt"
    MODEL_PATH = os.getenv('AMR_MODEL_PATH', str(Path.home() / 'pinky_pro/amr/runs/yolo11n_person_amr_cart/weights/best.pt'))

    YOLO_IMAGE_SIZE = 640
    YOLO_CONFIDENCE = 0.4

    # 카메라가 실제로 보는 전방 영역만 LiDAR 후보로 사용
    CAMERA_HALF_FOV_DEG = CAMERA_HFOV_DEG / 2.0

    # LiDAR 군집화 설정
    CLUSTER_DISTANCE_THRESHOLD = 0.15  # 인접 포인트 간 거리 차이(m)
    CLUSTER_MIN_POINTS = 2
    CLUSTER_MAX_GAP_DEG = 1.5          # 군집 내 인접 측정점의 최대 각도 간격

    # YOLO와 LiDAR 장애물 방향 매칭 시 Bounding Box 바깥 허용 각도
    YOLO_MATCH_MARGIN_DEG = 3.0

    # 센서 데이터 유효시간
    DETECTION_TIMEOUT = 1.0
    SCAN_TIMEOUT = 1.0

    # 시간적 안정화 설정
    EMA_ALPHA = 0.3

    # 타깃 연속성 유지 설정
    TRACKING_ANGLE_THRESHOLD_DEG = 8.0
    TRACKING_DISTANCE_THRESHOLD = 0.30

    # 새로운 장애물이 기존 타깃보다 충분히 가까우면 타깃 변경
    TARGET_SWITCH_DISTANCE_MARGIN = 0.07

    # 장애물 회피 설정
    LINEAR_SPEED = 0.05
    AVOID_ANGULAR_SPEED = 0.35
    AVOID_DISTANCE = 0.15       # 이 거리보다 가까우면 회피 시작
    RELEASE_DISTANCE = 0.20    # 이 거리 이상이면 회피 종료

    # 사람 정지 거리 (m)
    PERSON_STOP_DISTANCE = 0.12

    # Footprint in base frame (x forward, y left).
    ROBOT_WIDTH = 0.11
    ROBOT_LENGTH = 0.12
    SAFETY_MARGIN = 0.001
    EARLY_CLEARANCE = 0.015
    HARD_MARGIN = 0.0035
    ESCAPE_SPEED = 0.015
    RECOVERY_OPTIONS = (0.05, 0.04, 0.03, 0.02, 0.01)
    BRAKE_ALLOWANCE = 0.01
    LIDAR_X = -0.017  # verify TF on each robot
    LIDAR_Y = 0.0
    LOOKAHEAD = 0.25
    FORWARD_LOOKAHEAD = 0.05
    ANGLE_STEP = 5
    CANDIDATE_DISTANCES = (0.25, 0.15, 0.10, 0.05)
    MAX_REPLAN = 3
    REPLAN_WAIT = 0.5
    MAX_TURN_DEG = 90
    AVOID_TIMEOUT = 120.0
    NO_PROGRESS_TIMEOUT = 8.0
    PROGRESS_DISTANCE = 0.01
    PROGRESS_ANGLE = math.radians(2.0)
    REVISIT_DISTANCE = 0.025
    REVISIT_ANGLE = math.radians(10.0)
    ODOM_TIMEOUT = 0.3
    CONTROL_TIMEOUT = 0.3
    TURN_TOL = math.radians(0.5)
    RECOVERY_DISTANCE = 0.05
    RECOVERY_SPEED = 0.025
    MAX_RECOVERY = 2
    MAX_TOTAL_PLANS = 20
    LOOKAHEAD_TOP_K = 8
    EXPANDED_TOP_K = 24
    MICRO_DISTANCES = (0.03, 0.02)
    MICRO_ARC_ANGLES = (5, 10)
    ARC_ENABLED = os.getenv('AMR_ENABLE_ARC', '1') == '1'
    ARC_RADII = (0.10, 0.15, 0.20, 0.30)
    ARC_ANGLES = (15, 30, 45, 60)
    ARC_SPEED = 0.03
    ARC_POSITION_TOL = 0.008
    ARC_YAW_TOL = math.radians(3)
    ARC_BONUS = 0.015
    NEXT_ANGLES = (0, -15, 15, -30, 30, -45, 45, -60, 60, -90, 90)
    NEXT_DISTANCES = (0.10, 0.05)
    ALIGN_TOL = math.radians(3)
    DIST_TOL = 0.005
    DRY_RUN = not (os.getenv('AMR_ENABLE_MOTION') == '1' and 'V424_CHANNEL' in os.environ)
    SCAN_TOPIC = os.getenv('AMR_SCAN_TOPIC', T('/scan'))

    def normalize_angle(angle):
        """각도를 [-pi, pi] 범위로 정규화."""
        return math.atan2(math.sin(angle), math.cos(angle))


    def robot_to_lidar_angle(robot_angle):
        """
        로봇 기준 각도 -> LiDAR 원본 각도.
        """
        return normalize_angle(-robot_angle - math.pi)


    def lidar_to_robot_angle(lidar_angle):
        """LiDAR 원본 각도 -> 로봇 기준 각도.
        전방 0도, 오른쪽(시계 방향) 양수, 왼쪽 음수.
        """
        return normalize_angle(-(lidar_angle + math.pi))


    def camera_x_to_angle(x_pixel, image_width):
        """영상의 x 픽셀 위치를 카메라 중심 기준 각도로 변환."""
        normalized_x = (2.0 * x_pixel / image_width) - 1.0
        return math.degrees(
            math.atan(
                normalized_x * math.tan(math.radians(CAMERA_HFOV_DEG / 2.0))
            )
        )


    class SensorFusion(Node):

        def __init__(self):
            super().__init__('sensor_fusion_dynamic')
            self.dynamic_data = {}
            self.dynamic_path = None
            self.person_seen = False
            self.person_count = 0
            self.clear_since = None
            self.dynamic_wait = False
            self.planning_snapshot = None
            self.vision = None
            self.last_detection_time = None
            self.create_subscription(String, T("/amr/vision_detections"), self.vision_callback, 1)
            for typ, topic, key in [(RosPath,T('/human_tracking/predicted_path'),'path'), (Bool,T('/human_tracking/valid'),'track'), (Bool,T('/human_tracking/prediction_valid'),'valid')]:
                self.create_subscription(typ, topic, lambda m,k=key: self.dynamic_data.__setitem__(k,(m,time.monotonic())),10)

            # ==================================
            # 센서 데이터
            # ==================================

            self.scan_data = None
            self.last_scan_time = 0.0
            self.target_valid = False

            # EMA 필터 상태
            self.filtered_angle = None
            self.filtered_distance = None

            # 타깃 추적 상태
            self.previous_target_angle = None
            self.previous_target_distance = None

            # 사람 정지
            self.person_stop_active = False

            # ==================================
            # ROS 2 구독
            # ==================================

            self.scan_sub = self.create_subscription(
                LaserScan,
                SCAN_TOPIC,
                self.scan_callback,
                qos_profile_sensor_data
            )

            # ==================================
            # ROS 2 발행
            # 기존 토픽 이름을 유지해 기존 구독 코드와의 호환성 보존
            # /yolo/target_angle에는 최종 선택된 장애물의 로봇 기준 각도를 발행
            # ==================================

            self.angle_pub = self.create_publisher(
                Float32,
                T('/yolo/target_angle'),
                10
            )

            self.distance_pub = self.create_publisher(
                Float32,
                T('/sensor_fusion/target_distance'),
                10
            )

            self.point_pub = self.create_publisher(
                PointStamped,
                T('/sensor_fusion/target_point'),
                10
            )

            # /cmd_vel 발행 및 회피 상태
            self.cmd_pub = None  # Only launcher owns /cmd_vel
            self.avoid_state = 'FORWARD'
            self.avoid_direction = 0.0
            self.avoid_started = 0.0
            self.last_dry_log = 0.0
            self.odom = None
            self.last_odom_time = 0.0
            self.odom_sub = self.create_subscription(
                Odometry, T('/odom'), self.odom_callback, qos_profile_sensor_data)
            self.command_lock = threading.Lock()
            self.last_command_time = 0.0
            self.watchdog = self.create_timer(0.05, self.watchdog_tick)
            self.reference_yaw = None
            self.replan_count = 0
            self.recovery_count = 0
            self.total_plans = 0
            self.last_frame_time = 0.0

            # person 감지 시 최우선 정지 상태
            self.person_stop_active = False
            self.last_person_log_time = 0.0

            self.get_logger().info(
                'LiDAR-first Sensor Fusion + Obstacle Avoidance Started'
            )

        # ======================================
        # /cmd_vel 속도 명령 및 장애물 회피 제어
        # ======================================

        def vision_callback(self, msg):
            try:
                data = json.loads(msg.data)
                stamp = int(data['stamp_ns'])
                age = (self.get_clock().now().nanoseconds-stamp)*1e-9
                if not 0 <= age <= .3: return
                ds = data['detections']
                if not isinstance(ds,list): return
                for d in ds:
                    if not isinstance(d['class_name'],str) or not all(math.isfinite(float(d[k])) for k in ('left_angle','right_angle','confidence')): return
                self.vision = (ds,stamp,time.monotonic())
                self.last_frame_time = self.vision[2]
            except (ValueError, TypeError, KeyError, OverflowError):
                return

        def refresh_vision(self):
            v = self.vision
            if v is None: return None
            ds,stamp,receipt = v
            if time.monotonic()-receipt > .3 or not 0 <= (self.get_clock().now().nanoseconds-stamp)*1e-9 <= .3: return None
            self.last_frame_time = receipt
            if ds: self.last_detection_time = receipt
            return ds

        def dynamic_ready(self, detections):
            now = time.monotonic()
            self.person_count = sum(d['class_name'].strip().lower() == 'person' for d in detections)
            if self.person_count:
                self.person_seen = True
                self.clear_since = None
            self.dynamic_path = None
            data = self.dynamic_data.copy()
            if self.person_count > 1:
                return False
            if not self.person_seen:
                if self.clear_since is None: self.clear_since = now
                return now-self.clear_since >= 1.0
            # Once a person has been seen, loss is NOT treated as a clear scene.
            if any(k not in data or now-data[k][1] > .3 for k in ('path','track','valid')):
                return False
            if not data['track'][0].data or not data['valid'][0].data:
                return False
            p = data['path'][0]
            age = (self.get_clock().now().nanoseconds - p.header.stamp.sec*10**9-p.header.stamp.nanosec)*1e-9
            if p.header.frame_id != 'odom' or len(p.poses)!=21 or not 0<=age<=.3:
                return False
            pts = np.array([(z.pose.position.x,z.pose.position.y) for z in p.poses],dtype=float)
            if not np.isfinite(pts).all(): return False
            # Do not extrapolate beyond the supplied horizon.
            self.dynamic_path = (pts, age, now)
            return True

        def dynamic_ttc(self, deg=0., travel=0., k=0., command=None):
            if self.planning_snapshot is not None and command is None:
                ego, path = self.planning_snapshot
                if path is None: return None
                pts, age, _ = path
                return collision_time(ego,pts,age,deg,travel,k)
            if self.dynamic_path is None: return None
            pts,age,received = self.dynamic_path
            if self.odom is None: return 0.
            age += time.monotonic()-received
            if age >= .3: return 0.
            return collision_time(self.odom[:3],pts,age,deg,travel,k,command)

        def dynamic_candidate(self, deg, travel, k=0.):
            return self.dynamic_ttc(deg,travel,k) is None

        def hold_dynamic(self, reason):
            self.dynamic_wait = True
            self.get_logger().warn('[DYNAMIC HOLD] '+reason, throttle_duration_sec=.5)
            self.publish_cmd(0.,0.)

        def odom_callback(self, msg):
            p = msg.pose.pose.position
            q = msg.pose.pose.orientation
            yaw = math.atan2(2*(q.w*q.z+q.x*q.y), 1-2*(q.y*q.y+q.z*q.z))
            if all(math.isfinite(v) for v in (p.x,p.y,yaw)):
                self.odom = (p.x,p.y,yaw,time.monotonic())

        def sensors_ready(self):
            now = time.monotonic()
            odom = self.odom
            return (odom is not None and now-odom[3] <= ODOM_TIMEOUT
                    and now-self.last_scan_time <= CONTROL_TIMEOUT
                    and now-self.last_frame_time <= CONTROL_TIMEOUT)

        def watchdog_tick(self):
            with self.command_lock:
                if self.cmd_pub is not None and rclpy.ok():
                    if not self.sensors_ready() or time.monotonic()-self.last_command_time > CONTROL_TIMEOUT:
                        self.cmd_pub.publish(Twist())

        def publish_cmd(self, linear, angular):
            if linear or angular:
                ds = self.refresh_vision()
                if ds is None or not self.dynamic_ready(ds):
                    linear = angular = 0.
                    self.dynamic_wait = True
            if (linear or angular) and self.dynamic_path is not None:
                ttc = self.dynamic_ttc(command=(linear,angular))
                if ttc is not None:
                    # Try a slower command preserving curvature, only if verified safe.
                    scale = min(1., .02/abs(linear)) if linear else 1.
                    if scale < 1. and self.dynamic_ttc(command=(linear*scale,angular*scale)) is None:
                        linear,angular = linear*scale,angular*scale
                    else:
                        linear=angular=0.
                        self.dynamic_wait=True
                        self.get_logger().warn('[DYNAMIC STOP] command predicted unsafe',throttle_duration_sec=.5)
            with self.command_lock:
                if (linear or angular) and not self.sensors_ready():
                    linear = angular = 0.0
                self.last_command_time = time.monotonic()
                if DRY_RUN:
                    if self.last_command_time-self.last_dry_log >= 0.5:
                        self.get_logger().info(f'[DRY RUN] {self.avoid_state} v={linear:.3f} w={angular:.3f}')
                        self.last_dry_log = self.last_command_time
                    return
                self.send_final(float(linear),float(angular))

        def footprint_points(self):
            """All finite returns in base coordinates; no camera FOV restriction."""
            scan = self.scan_data
            if scan is None or time.monotonic() - self.last_scan_time > SCAN_TIMEOUT:
                return None
            if not len(scan.ranges) or scan.angle_increment == 0.0:
                return None
            # Require approximately full-circle scan and adequate usable samples.
            if abs(scan.angle_increment) * len(scan.ranges) < math.radians(350):
                return None
            points = []
            usable = 0
            for i, r in enumerate(scan.ranges):
                if r == math.inf:
                    # Assumes +inf means no return, not a sensor fault.
                    usable += 1
                    continue
                if not math.isfinite(r) or not scan.range_min <= r <= scan.range_max:
                    continue
                usable += 1
                theta = lidar_to_robot_angle(scan.angle_min + i * scan.angle_increment)
                points.append((LIDAR_X + r * math.cos(theta),
                               LIDAR_Y - r * math.sin(theta)))
            if not points or usable < 0.8 * len(scan.ranges):
                return None
            return points

        @staticmethod
        def path_metrics(points, heading_deg, travel, escape=False, require_exit=False, debug=False):
            # Signed distance to rectangular footprint, sampled over swept motion.
            if points is None:
                return False, -math.inf
            pts = np.asarray(points, dtype=float).reshape(-1, 2)
            if not len(pts):
                return True, math.inf
            hx = ROBOT_LENGTH / 2 + SAFETY_MARGIN + 0.005
            hy = ROBOT_WIDTH / 2 + SAFETY_MARGIN + 0.005
            def clearance(x, y, h, ax, ay):
                c, sn = math.cos(h), math.sin(h)
                dx, dy = pts[:,0]-x, pts[:,1]-y
                qx = np.abs(c*dx+sn*dy)-ax
                qy = np.abs(-sn*dx+c*dy)-ay
                return np.hypot(np.maximum(qx,0),np.maximum(qy,0))+np.minimum(np.maximum(qx,qy),0)
            initial = clearance(0,0,0,hx,hy)
            intruded = initial <= 0
            escape = escape and bool(intruded.any())
            previous = initial.copy()
            n = max(1, math.ceil(abs(heading_deg)/2))
            h = math.radians(heading_deg)
            poses = [(0.,0.,h*i/n) for i in range(n+1)]
            m = max(1,math.ceil(abs(travel)/0.005))
            poses += [(travel*i/m*math.cos(h),travel*i/m*math.sin(h),h) for i in range(1,m+1)]
            minimum = math.inf
            for x,y,yaw in poses:
                d = clearance(x,y,yaw,hx,hy)
                minimum = min(minimum,float(d.min()))
                if escape:
                    hard = clearance(x,y,yaw,ROBOT_LENGTH/2+HARD_MARGIN,ROBOT_WIDTH/2+HARD_MARGIN)
                    bad = (hard <= 0) | (~intruded & (d <= 0)) | (intruded & (d < previous-1e-8))
                    previous = d
                else:
                    bad = d <= 0
                if bad.any():
                    if debug:
                        px,py=pts[np.flatnonzero(bad)[0]]
                        print(f'[COLLISION] point=({px:.3f},{py:.3f}) pose=({x:.3f},{y:.3f}) yaw={math.degrees(yaw):.1f}',flush=True)
                    return False,minimum
            if escape:
                if require_exit and (previous <= 0).any():
                    return False,minimum
                if not require_exit and not (previous[intruded] > initial[intruded]+1e-6).any():
                    return False,minimum
            return True,minimum

        @staticmethod
        def path_clear(points, heading_deg, travel=LOOKAHEAD, debug=False):
            return SensorFusion.path_metrics(points,heading_deg,travel,debug=debug)[0]

        @staticmethod
        def endpoint_points(points, deg, travel):
            h = math.radians(deg)
            c, sn = math.cos(h), math.sin(h)
            pts = np.asarray(points, dtype=float).reshape(-1, 2)
            return np.column_stack((c*pts[:,0]+sn*pts[:,1]-travel,
                                    -sn*pts[:,0]+c*pts[:,1]))

        def rotation_clear(self, points, deg, debug=False):
            horizon = deg + math.copysign(1.0, deg) if abs(deg) > 1e-9 else 0.0
            return self.path_clear(points, horizon, 0, debug=debug)

        def rotation_failed(self, x, y, yaw, deg):
            # Reject longer turns crossing a previously blocked angular sweep.
            return any(math.hypot(x-fx,y-fy) <= 0.005 and
                       abs(normalize_angle(yaw-fyaw)) <= math.radians(3) and
                       deg*fd > 0 and abs(deg) >= max(0,abs(fd)-3)
                       for fx,fy,fyaw,fd in self.failed_turns)

        def checked_candidate(self, points, deg, travel):
            ok, clearance = self.path_metrics(points, deg, travel+BRAKE_ALLOWANCE)
            if not ok:
                return False, clearance
            if not self.rotation_clear(points, deg):
                return False, clearance
            for offset in (-0.5, 0.5):
                ok, margin = self.path_metrics(points, deg+offset, travel+BRAKE_ALLOWANCE)
                clearance = min(clearance, margin)
                if not ok:
                    return False, clearance
            return True, clearance

        @staticmethod
        def arc_pose(k, distance):
            h = k * distance
            return math.sin(h)/k, (1-math.cos(h))/k, h

        @staticmethod
        def arc_metrics(points, k, distance, debug=False):
            if points is None:
                return False, -math.inf
            pts = np.asarray(points, dtype=float).reshape(-1,2)
            if not len(pts):
                return True, math.inf
            hx = ROBOT_LENGTH/2 + SAFETY_MARGIN + 0.005
            hy = ROBOT_WIDTH/2 + SAFETY_MARGIN + 0.005
            n = max(1, math.ceil(distance/0.005), math.ceil(abs(k*distance)/math.radians(2)))
            minimum = math.inf
            for i in range(n+1):
                x,y,h = SensorFusion.arc_pose(k,distance*i/n)
                c,sn = math.cos(h),math.sin(h)
                dx,dy = pts[:,0]-x,pts[:,1]-y
                qx = np.abs(c*dx+sn*dy)-hx
                qy = np.abs(-sn*dx+c*dy)-hy
                d = np.hypot(np.maximum(qx,0),np.maximum(qy,0))+np.minimum(np.maximum(qx,qy),0)
                minimum = min(minimum,float(d.min()))
                if minimum <= 0:
                    if debug:
                        px,py = pts[int(np.argmin(d))]
                        print(f'[ARC COLLISION] point=({px:.3f},{py:.3f}) pose=({x:.3f},{y:.3f}) yaw={math.degrees(h):.1f}',flush=True)
                    return False,minimum
            return True,minimum

        def arc_candidates(self, pts, yaw, x, y, micro=False):
            result = []
            for radius in ARC_RADII:
                for angle in (MICRO_ARC_ANGLES if micro else ARC_ANGLES):
                    for sign in (-1,1):
                        k = sign/radius
                        travel = radius*math.radians(angle)
                        if not (0.02 if micro else 0.045) <= travel <= LOOKAHEAD:
                            continue
                        if not self.dynamic_candidate(0.,travel,k):
                            continue
                        ex,ey,h = self.arc_pose(k,travel)
                        target = normalize_angle(yaw+h)
                        if any(math.hypot(x-fx,y-fy)<=0.025 and abs(normalize_angle(target-fh))<=math.radians(5) and travel>=fd-0.005 for fx,fy,fh,fd,fk in self.failed_arcs if abs(k-fk) <= 0.05*abs(k)):
                            continue
                        checks = [self.arc_metrics(pts,k*f,travel+BRAKE_ALLOWANCE) for f in (0.95,1.,1.05)]
                        if not all(ok for ok,_ in checks):
                            continue
                        clearance = min(m for _,m in checks)
                        c,sn = math.cos(h),math.sin(h)
                        dx,dy = pts[:,0]-ex,pts[:,1]-ey
                        end = np.column_stack((c*dx+sn*dy,-sn*dx+c*dy))
                        err = normalize_angle(self.reference_yaw-target)
                        restore = self.checked_candidate(end,math.degrees(err),0.15)[0]
                        margin = self.path_metrics(end,0,0)[1]
                        ref = normalize_angle(self.reference_yaw-yaw)
                        score = ex*math.cos(ref)+ey*math.sin(ref)+0.07*int(restore)+3*min(clearance,0.03)+3*min(margin,0.03)+ARC_BONUS
                        result.append((score,math.degrees(h),travel,target,end,restore,k))
            return result

        def next_step(self, points, yaw, expanded=False):
            # Predict a second motion from the first endpoint using current scan only.
            best = None
            for distance in (NEXT_DISTANCES + MICRO_DISTANCES if expanded else NEXT_DISTANCES):
                for deg in NEXT_ANGLES:
                    ok, clearance = self.checked_candidate(points, deg, distance)
                    if not ok:
                        continue
                    err = normalize_angle(self.reference_yaw-yaw-math.radians(deg))
                    forward = distance*math.cos(err)
                    score = forward + 2*min(clearance,0.03)-0.0005*abs(deg)
                    if best is None or score > best[0]:
                        best = (score, deg, distance)
            if expanded and ARC_ENABLED:
                for radius in ARC_RADII:
                    for angle in (10, 15, 30):
                        distance = radius*math.radians(angle)
                        if not 0.02 <= distance <= 0.10:
                            continue
                        for sign in (-1, 1):
                            k = sign/radius
                            checks = [self.arc_metrics(points,k*f,distance+BRAKE_ALLOWANCE) for f in (0.95,1.,1.05)]
                            if not all(ok for ok,_ in checks):
                                continue
                            ex,ey,h = self.arc_pose(k,distance)
                            ref = normalize_angle(self.reference_yaw-yaw)
                            score = ex*math.cos(ref)+ey*math.sin(ref)+2*min(min(m for _,m in checks),0.03)-0.0005*angle
                            if best is None or score > best[0]:
                                best = (score, math.degrees(h), distance, k)
            return best

        def choose_direction(self, points, obstacle_angle, yaw, x, y):
            preferred = -1 if obstacle_angle < 0 else 1
            pts = np.asarray(points,dtype=float).reshape(-1,2)
            # All tested motions fit within this radius, including both steps.
            pts = pts[np.hypot(pts[:,0],pts[:,1]) <= 0.55]
            candidates = []
            angles = [0]+[sign*m for m in range(ANGLE_STEP,MAX_TURN_DEG+1,ANGLE_STEP) for sign in (preferred,-preferred)]
            def add_straight(distances):
                for travel in distances:
                    for deg in angles:
                        if not self.dynamic_candidate(deg,travel):
                            continue
                        target = normalize_angle(yaw+math.radians(deg))
                        if self.rotation_failed(x,y,yaw,deg):
                            continue
                        if any(math.hypot(x-fx,y-fy) <= 0.025 and
                               abs(normalize_angle(target-fh)) <= math.radians(5) and
                               travel >= fd-0.005 for fx,fy,fh,fd in self.failed_paths):
                            continue
                        ok, clearance = self.checked_candidate(pts,deg,travel)
                        if not ok:
                            continue
                        end = self.endpoint_points(pts,deg,travel)
                        err = normalize_angle(self.reference_yaw-target)
                        restore = self.checked_candidate(end,math.degrees(err),0.15)[0]
                        endpoint_margin = self.path_metrics(end,0,0)[1]
                        score = travel*math.cos(err)-0.0005*abs(deg)+0.07*int(restore)+3*min(clearance,0.03)+3*min(endpoint_margin,0.03)
                        candidates.append((score,deg,travel,target,end,restore,0.0))
            add_straight(CANDIDATE_DISTANCES)
            if ARC_ENABLED:
                candidates.extend(self.arc_candidates(pts,yaw,x,y))
            candidates.sort(key=lambda item:item[0],reverse=True)
            def evaluate(pool, expanded):
                best = None
                for score,deg,travel,target,end,restore,k in pool:
                    second = self.next_step(end,target,expanded=expanded)
                    if second is None and not restore:
                        continue
                    combined = score + (0.5*second[0] if second is not None else 0.0)
                    if best is None or combined > best[0]:
                        best = (combined,deg,travel,second,restore,k)
                return best
            best = evaluate(candidates[:LOOKAHEAD_TOP_K], False)
            if best is None:
                self.get_logger().info(f'[SEARCH EXPAND] safe first-step candidates={len(candidates)}; top={EXPANDED_TOP_K}')
                best = evaluate(candidates[:EXPANDED_TOP_K], True)
            if best is None:
                candidates.clear()
                add_straight(MICRO_DISTANCES)
                if ARC_ENABLED:
                    candidates.extend(self.arc_candidates(pts,yaw,x,y,micro=True))
                candidates.sort(key=lambda item:item[0],reverse=True)
                self.get_logger().info(f'[SEARCH MICRO] safe first-step candidates={len(candidates)}')
                best = evaluate(candidates[:EXPANDED_TOP_K], True)
            if best is None:
                self.get_logger().warn('[LOOKAHEAD] No verified continuation after adaptive search')
                return None
            _,deg,travel,second,restore,k = best
            self.get_logger().info(f'[LOOKAHEAD] first={deg} deg/{travel:.3f} m next={second} restore={restore}')
            return (1,deg,travel,k)

        def guarded_speed(self, points, travel, speed):
            ok, clearance = self.path_metrics(points,0,travel)
            if not ok:
                return 0.0
            return min(speed,ESCAPE_SPEED) if clearance < EARLY_CLEARANCE else speed

        def reset_progress(self, x, y, yaw, now):
            self.progress_pose = (x, y, yaw)
            self.progress_time = now

        def update_progress(self, x, y, yaw, now):
            px, py, ph = self.progress_pose
            if (math.hypot(x-px, y-py) >= PROGRESS_DISTANCE or
                    abs(normalize_angle(yaw-ph)) >= PROGRESS_ANGLE):
                self.reset_progress(x, y, yaw, now)
            return now-self.progress_time <= NO_PROGRESS_TIMEOUT

        def recovery_clear(self, points, direction, distance, debug=False):
            return (self.path_metrics(points,0,direction*distance,escape=True,require_exit=True,debug=debug)[0]
                    and self.path_metrics(points,0,direction*(distance+BRAKE_ALLOWANCE),escape=True,require_exit=True,debug=debug)[0])

        def start_recovery(self, points, x, y, yaw):
            if self.recovery_count >= MAX_RECOVERY:
                self.block_motion('Recovery limit reached')
                return
            # Escape only by straight translation; never relax physical guard.
            for direction in (-1,1):
                for distance in RECOVERY_OPTIONS:
                    if not self.recovery_clear(points,direction,distance):
                        continue
                    self.recovery_count+=1
                    self.recovery_start=(x,y,yaw)
                    self.recovery_goal=distance
                    self.recovery_sign=direction
                    self.avoid_state='RECOVERY'
                    self.get_logger().warn(f'[RECOVERY START] direction={direction} distance={distance:.3f}')
                    return
            self.block_motion('No safe translation recovery')

        def block_motion(self, reason):
            if self.avoid_state != 'BLOCKED':
                self.get_logger().warn(f'[BLOCKED] {reason}')
            self.avoid_state = 'BLOCKED'
            self.avoid_direction = 0.0
            self.publish_cmd(0.0, 0.0)

        def request_replan(self, reason):
            self.publish_cmd(0, 0)
            if self.avoid_state in ('AVOID_TURN','ALIGN') and reason == 'Rotation blocked':
                x,y,yaw,_ = self.odom
                goal = self.reference_yaw if self.avoid_state == 'ALIGN' else self.goal_yaw
                self.failed_turns.append((x,y,yaw,math.degrees(normalize_angle(goal-yaw))))
                self.failed_turns = self.failed_turns[-30:]
                self.get_logger().warn('[FAILED TURN] Remembered blocked angular sweep')
            elif self.avoid_state in ('AVOID_TURN','AVOID_PASS') and reason in (
                    'Pass blocked','Early clearance warning','Pass heading drift','Pass start blocked'):
                x,y,yaw,_ = self.odom
                remaining = self.goal_travel
                if self.avoid_state == 'AVOID_PASS':
                    sx,sy,sh = self.pass_start
                    remaining -= (x-sx)*math.cos(sh)+(y-sy)*math.sin(sh)
                self.failed_paths.append((x,y,self.goal_yaw,max(0.005,remaining)))
                self.failed_paths = self.failed_paths[-30:]
                self.get_logger().warn('[FAILED PATH] Remembered blocked direction and distance')
            if self.avoid_state == 'AVOID_ARC' and reason in ('Arc blocked','Arc tracking drift'):
                x,y,yaw,_ = self.odom
                self.failed_arcs.append((x,y,self.goal_yaw,max(0.005,self.goal_travel-normalize_angle(yaw-self.arc_start[2])/self.arc_k),self.arc_k))
                self.failed_arcs = self.failed_arcs[-30:]
                self.get_logger().warn('[FAILED PATH] Remembered blocked arc')
            self.avoid_state = 'REPLAN' 
            self.replan_started = time.monotonic()
            self.get_logger().warn(f'[REPLAN START] {reason}')

        def control_obstacle(self, angle, distance):
            now = time.monotonic()
            if self.avoid_state == 'BLOCKED':
                self.publish_cmd(0, 0)
                return
            if not self.sensors_ready():
                self.publish_cmd(0, 0)
                return
            points = self.footprint_points()
            if points is None:
                self.publish_cmd(0, 0)
                return
            x,y,yaw,_ = self.odom
            if self.reference_yaw is None:
                self.reference_yaw = yaw
            if self.dynamic_wait:
                self.dynamic_wait = False
                if self.avoid_state != 'FORWARD':
                    self.reset_progress(x,y,yaw,now)
                    self.avoid_started=now
                    self.plan_history=[]
                    self.replan_count=0
                    self.request_replan('Dynamic situation changed')
                    return
            state = self.avoid_state
            if state == 'FORWARD':
                if distance >= AVOID_DISTANCE and self.path_clear(points, 0, FORWARD_LOOKAHEAD) and self.dynamic_ttc(command=(LINEAR_SPEED,0.)) is None:
                    self.publish_cmd(self.guarded_speed(points, FORWARD_LOOKAHEAD, LINEAR_SPEED), 0)
                    return
                self.avoid_started = now
                self.reset_progress(x, y, yaw, now)
                self.plan_history = []
                self.failed_paths = []
                self.failed_turns = []
                self.failed_arcs = []
                self.force_replan = False
                self.replan_count = 0
                self.total_plans = 0
                self.recovery_count = 0
                self.request_replan('Obstacle ahead')
                return
            if now-self.avoid_started > AVOID_TIMEOUT:
                self.block_motion('Avoidance timeout')
                return
            if not self.update_progress(x, y, yaw, now):
                self.block_motion('No odometry progress for 8 s')
                return
            if state == 'RECOVERY':
                sx, sy, sh = self.recovery_start
                progress = self.recovery_sign*((x-sx)*math.cos(sh)+(y-sy)*math.sin(sh))
                remaining = self.recovery_goal-progress
                if remaining <= 0.002:
                    self.replan_count = 0
                    self.get_logger().info(f'[RECOVERY DONE] actual={progress:.3f} m')
                    self.force_replan = True
                    self.plan_history.clear()
                    self.get_logger().info('[RECOVERY REPLAN] Fresh search after translation')
                    self.request_replan('Recovery completed')
                    return
                if abs(normalize_angle(sh-yaw)) > math.radians(3) or not self.recovery_clear(points,self.recovery_sign,remaining,debug=True):
                    self.replan_count = 0
                    self.request_replan('Recovery interrupted; search again')
                    return
                self.publish_cmd(self.recovery_sign*ESCAPE_SPEED, 0)
                return
            if state == 'REPLAN':
                self.publish_cmd(0,0)
                if now-self.replan_started < REPLAN_WAIT:
                    return
                if self.total_plans >= MAX_TOTAL_PLANS:
                    self.block_motion('Total plan limit reached')
                    return
                if self.replan_count >= MAX_REPLAN:
                    self.start_recovery(points, x, y, yaw)
                    return
                visits = sum(math.hypot(x-px, y-py) <= REVISIT_DISTANCE and
                             abs(normalize_angle(yaw-ph)) <= REVISIT_ANGLE
                             for px, py, ph in self.plan_history)
                if visits >= 2 and not self.force_replan:
                    self.get_logger().warn('[LOOP DETECTED] Repeated planning pose')
                    self.start_recovery(points, x, y, yaw)
                    return
                self.force_replan = False
                self.plan_history.append((x, y, yaw))
                self.replan_count += 1
                self.total_plans += 1
                started = time.monotonic()
                self.planning_snapshot = ((x,y,yaw), self.dynamic_path)
                try:
                    choice = self.choose_direction(points, angle, yaw, x, y)
                finally:
                    self.planning_snapshot = None
                self.get_logger().info(f'[PLAN COMPUTE] {(time.monotonic()-started)*1000:.1f} ms')
                ds = self.refresh_vision()
                if ds is None or not self.dynamic_ready(ds) or not self.sensors_ready():
                    self.hold_dynamic('Fresh input unavailable after planning')
                    return
                fresh = self.footprint_points()
                nx,ny,nh,_ = self.odom
                if fresh is None or math.hypot(nx-x,ny-y) > .005 or abs(normalize_angle(nh-yaw)) > math.radians(1):
                    self.request_replan('Pose or scan changed during planning')
                    return
                if choice is not None:
                    sign,deg,travel,k = choice
                    static_ok = (all(self.arc_metrics(fresh,k*f,travel+BRAKE_ALLOWANCE)[0] for f in (.95,1.,1.05)) if k else self.checked_candidate(fresh,sign*deg,travel)[0])
                    ds = self.refresh_vision()
                    if ds is None or not self.dynamic_ready(ds) or not self.sensors_ready() or not static_ok or not self.dynamic_candidate(0. if k else sign*deg,travel,k):
                        self.get_logger().warn('[PLAN REVALIDATE] rejected')
                        self.request_replan('Latest data rejected candidate')
                        return
                    self.get_logger().info('[PLAN REVALIDATE] passed')
                if choice is None and self.dynamic_path is not None:
                    self.hold_dynamic('No safe predicted candidate')
                    return
                if choice is None:
                    self.request_replan('No feasible corridor')
                    return
                sign, magnitude, travel, k = choice
                self.turn_start = yaw
                self.goal_yaw = normalize_angle(yaw+math.radians(sign*magnitude))
                self.goal_travel = travel
                if k:
                    self.arc_start = (x,y,yaw)
                    self.arc_k = k
                    self.avoid_state = 'AVOID_ARC'
                    self.get_logger().info(f'[ARC PLAN] radius={1/abs(k):.3f} m angle={magnitude:.1f} travel={travel:.3f} m')
                    return
                self.avoid_state = 'AVOID_TURN'
                self.get_logger().info(f'[PLAN] angle={sign*magnitude} deg travel={travel:.3f} m')
                return
            if state == 'AVOID_ARC':
                sx,sy,sh = self.arc_start
                k = self.arc_k
                delta = normalize_angle(yaw-sh)
                progress = delta/k
                remaining = self.goal_travel-progress
                ex,ey,_ = self.arc_pose(k,max(0.,progress))
                dx,dy = x-sx,y-sy
                lx = math.cos(sh)*dx+math.sin(sh)*dy
                ly = -math.sin(sh)*dx+math.cos(sh)*dy
                drift = math.hypot(lx-ex,ly-ey)
                if drift > ARC_POSITION_TOL or progress < -0.005 or remaining < -0.005:
                    self.request_replan('Arc tracking drift')
                    return
                if remaining <= min(DIST_TOL,ARC_YAW_TOL/abs(k)):
                    self.publish_cmd(0,0)
                    self.get_logger().info(f'[ARC DONE] target={self.goal_travel:.3f} actual={progress:.3f} drift={drift:.3f} m')
                    if progress >= 0.10:
                        self.replan_count = 0
                    err = normalize_angle(self.reference_yaw-yaw)
                    if self.checked_candidate(points,math.degrees(err),0.15)[0]:
                        self.avoid_state = 'ALIGN'
                    else:
                        self.request_replan('Original heading not clear')
                    return
                checks = [self.arc_metrics(points,k*f,remaining+BRAKE_ALLOWANCE,debug=(f==1.)) for f in (1.,0.95,1.05)]
                if not all(ok for ok,_ in checks):
                    self.request_replan('Arc blocked')
                    return
                speed = min(ARC_SPEED, AVOID_ANGULAR_SPEED/abs(k), max(0.008,remaining))
                if min(m for _,m in checks) < EARLY_CLEARANCE:
                    speed = min(speed,ESCAPE_SPEED)
                self.publish_cmd(speed,k*speed)
                return
            if state in ('AVOID_TURN','ALIGN'):
                goal = self.goal_yaw if state == 'AVOID_TURN' else self.reference_yaw
                err = normalize_angle(goal-yaw)
                tol = TURN_TOL if state == 'AVOID_TURN' else ALIGN_TOL
                if abs(err) <= tol:
                    self.publish_cmd(0,0)
                    if state == 'AVOID_TURN':
                        self.get_logger().info(f'[TURN DONE] actual={math.degrees(normalize_angle(yaw-self.turn_start)):.1f} error={math.degrees(err):.1f} deg')
                        if not self.path_clear(points,0,self.goal_travel+BRAKE_ALLOWANCE,debug=True):
                            self.request_replan('Pass start blocked')
                            return
                        self.pass_start = (x,y,yaw)
                        self.avoid_state = 'AVOID_PASS'
                    else:
                        self.get_logger().info(f'[ALIGN DONE] error={math.degrees(err):.1f} deg')
                        self.avoid_state = 'FORWARD'
                    return
                # Check remaining rotation plus a small braking allowance.
                if not self.rotation_clear(points,math.degrees(err),debug=True):
                    self.request_replan('Rotation blocked')
                    return
                self.publish_cmd(0,math.copysign(min(AVOID_ANGULAR_SPEED,max(0.04,abs(err)*1.5)),err))
                return
            if state == 'AVOID_PASS':
                sx,sy,sh = self.pass_start
                progress = (x-sx)*math.cos(sh)+(y-sy)*math.sin(sh)
                remaining = self.goal_travel-progress
                if remaining <= DIST_TOL:
                    self.publish_cmd(0,0)
                    self.get_logger().info(f'[PASS DONE] target={self.goal_travel:.3f} actual={progress:.3f} m')
                    if progress >= 0.10:
                        self.replan_count = 0
                    err = normalize_angle(self.reference_yaw-yaw)
                    if self.checked_candidate(points,math.degrees(err),0.15)[0]:
                        self.avoid_state = 'ALIGN'
                    else:
                        self.request_replan('Original heading not clear')
                    return
                if abs(normalize_angle(sh-yaw)) > math.radians(5):
                    self.request_replan('Pass heading drift')
                    return
                horizon = min(0.05,remaining+BRAKE_ALLOWANCE)
                if not self.path_clear(points,0,horizon,debug=True):
                    self.request_replan('Pass blocked')
                    return
                speed = self.guarded_speed(points,horizon,min(LINEAR_SPEED,max(0.015,remaining)))
                if speed <= ESCAPE_SPEED and not self.path_clear(points,0,remaining+BRAKE_ALLOWANCE):
                    self.request_replan('Early clearance warning')
                    return
                self.publish_cmd(speed,0)
                return
            self.block_motion('Unknown state')

        def obstacle_lost(self):
            # Losing the fused target does not bypass geometric collision checks.
            self.control_obstacle(0.0, math.inf)

        # ======================================
        # LiDAR 데이터 수신
        # ======================================

        def scan_callback(self, msg):
            self.scan_data = msg
            self.last_scan_time = time.monotonic()

        # ======================================
        # 잘못된 거리 데이터 발행
        # ======================================

        def publish_invalid_distance(self):
            if not self.target_valid:
                return

            msg = Float32()
            msg.data = 0.0
            self.distance_pub.publish(msg)

            # EMA 필터 초기화
            self.filtered_angle = None
            self.filtered_distance = None

            # 타깃 추적 정보 초기화
            self.previous_target_angle = None
            self.previous_target_distance = None

            self.target_valid = False

            self.get_logger().warn(
                'LiDAR Target Invalid (distance = 0.0)'
            )

        # ======================================
        # 1) LiDAR 전체 스캔에서 전방 장애물 군집 생성
        # ======================================

        def extract_lidar_clusters(self, scan):
            if not len(scan.ranges) or scan.angle_increment == 0.0:
                return []

            points = []

            for i, distance in enumerate(scan.ranges):
                if not math.isfinite(distance):
                    continue

                if distance < scan.range_min or distance > scan.range_max:
                    continue

                raw_angle = scan.angle_min + i * scan.angle_increment
                robot_angle = lidar_to_robot_angle(raw_angle)
                robot_angle_deg = math.degrees(robot_angle)

                # 카메라 시야각 안쪽의 전방 장애물만 후보로 사용
                if abs(robot_angle_deg) > CAMERA_HALF_FOV_DEG:
                    continue

                points.append({
                    'raw_angle': raw_angle,
                    'robot_angle': robot_angle,
                    'distance': float(distance)
                })

            if not points:
                return []

            # 로봇 기준 각도 순으로 정렬: 왼쪽(-) -> 오른쪽(+)
            points.sort(key=lambda p: p['robot_angle'])

            clusters = []
            current_cluster = [points[0]]

            for point in points[1:]:
                previous = current_cluster[-1]

                range_difference = abs(
                    point['distance'] - previous['distance']
                )
                angle_gap_deg = abs(math.degrees(
                    point['robot_angle'] - previous['robot_angle']
                ))

                if (
                    range_difference <= CLUSTER_DISTANCE_THRESHOLD
                    and angle_gap_deg <= CLUSTER_MAX_GAP_DEG
                ):
                    current_cluster.append(point)
                else:
                    if len(current_cluster) >= CLUSTER_MIN_POINTS:
                        clusters.append(current_cluster)
                    current_cluster = [point]

            if len(current_cluster) >= CLUSTER_MIN_POINTS:
                clusters.append(current_cluster)

            return clusters

        # ======================================
        # 2) 군집 중심 각도 / 거리 계산
        # ======================================

        @staticmethod
        def get_cluster_info(cluster):
            angle = math.atan2(
                sum(math.sin(p['robot_angle']) for p in cluster),
                sum(math.cos(p['robot_angle']) for p in cluster)
            )

            # 장애물 표면까지의 보수적인 거리: 군집 내 최소 거리
            distance = min(p['distance'] for p in cluster)

            return angle, distance

        # ======================================
        # 3) LiDAR 최단거리 장애물과 YOLO 결과 매칭
        # ======================================

        def apply_temporal_filter(self, current_angle, current_distance):

            # 최초 측정이면 현재값으로 초기화
            if self.filtered_angle is None:
                self.filtered_angle = current_angle
                self.filtered_distance = current_distance

            else:
                # 각도 EMA (원형 각도 계산)
                alpha = EMA_ALPHA

                sin_angle = (
                    (1 - alpha) * math.sin(self.filtered_angle)
                    + alpha * math.sin(current_angle)
                )

                cos_angle = (
                    (1 - alpha) * math.cos(self.filtered_angle)
                    + alpha * math.cos(current_angle)
                )

                self.filtered_angle = math.atan2(
                    sin_angle,
                    cos_angle
                )

                # 거리 필터
                # 장애물이 가까워지면 즉시 반영
                if current_distance < self.filtered_distance:
                    self.filtered_distance = current_distance

                # 장애물이 멀어지면 EMA 적용
                else:
                    self.filtered_distance = (
                        alpha * current_distance
                        + (1 - alpha) * self.filtered_distance
                    )

            return self.filtered_angle, self.filtered_distance

        # ======================================
        # 타깃 연속성 판단
        # ======================================

        def is_same_target(self, current_angle, current_distance):

            # 이전 타깃이 없으면 새로운 타깃으로 판단
            if (
                self.previous_target_angle is None
                or self.previous_target_distance is None
            ):
                return False

            previous_angle_deg = math.degrees(
                self.previous_target_angle
            )

            current_angle_deg = math.degrees(
                current_angle
            )

            # 각도 차이 계산
            angle_difference = abs(
                math.degrees(
                    normalize_angle(
                        current_angle - self.previous_target_angle
                    )
                )
            )

            # 거리 차이 계산
            distance_difference = abs(
                current_distance - self.previous_target_distance
            )

            # 각도와 거리 모두 허용 범위 안이면 동일 타깃
            return (
                angle_difference <= TRACKING_ANGLE_THRESHOLD_DEG
                and distance_difference <= TRACKING_DISTANCE_THRESHOLD
            )

        def match_yolo_detection(self, obstacle_angle, detections):
            """
            LiDAR가 선정한 장애물 각도가 YOLO Bounding Box의 각도 범위에
            들어가는지 확인한다. 매칭 실패 시 None을 반환한다.
            """
            obstacle_angle_deg = math.degrees(obstacle_angle)
            margin = YOLO_MATCH_MARGIN_DEG

            matched = []

            for detection in detections:
                left_angle = detection['left_angle']
                right_angle = detection['right_angle']

                if (
                    left_angle - margin
                    <= obstacle_angle_deg
                    <= right_angle + margin
                ):
                    matched.append(detection)

            if not matched:
                return None

            # 겹치는 박스가 여러 개면 confidence가 가장 높은 탐지 결과 사용
            return max(matched, key=lambda d: d['confidence'])

        # ======================================
        # 4) 전체 센서 퓨전 처리
        # ======================================

        def process_fusion(self, detections):
            now = time.monotonic()
            if not self.dynamic_ready(detections):
                self.hold_dynamic('Waiting for valid person prediction or clear startup')
                return

            # ==================================
            # YOLO 탐지 데이터 유효성 확인
            # ==================================
            detection_fresh = (
                len(detections) > 0
                and self.last_detection_time is not None
                and now - self.last_detection_time <= DETECTION_TIMEOUT
            )

        

            # LiDAR 데이터가 없거나 오래된 경우
            if (
                self.scan_data is None
                or now - self.last_scan_time > SCAN_TIMEOUT
            ):
                self.publish_invalid_distance()
                # LiDAR 데이터가 오래되면 안전을 위해 정지
                self.publish_cmd(0.0, 0.0)
                return

            scan = self.scan_data
            clusters = self.extract_lidar_clusters(scan)

            if not clusters:
                self.publish_invalid_distance()
                # 최신 스캔에서 전방 장애물이 보이지 않으면 직진
                if self.person_stop_active:
                    self.publish_cmd(0.0, 0.0)
                    return
                self.obstacle_lost()
                return

            # 각 군집의 거리와 방향 계산
            obstacle_candidates = []

            for cluster in clusters:
                cluster_angle, cluster_distance = self.get_cluster_info(cluster)

                obstacle_candidates.append({
                    'cluster': cluster,
                    'angle': cluster_angle,
                    'distance': cluster_distance
                })

            # ==================================
            # LiDAR + YOLO 사람 감지 거리 확인
            # ==================================

            person_obstacle = None

            if detection_fresh:

                for candidate in obstacle_candidates:

                    # LiDAR 장애물 방향과 YOLO 객체 방향 비교
                    matched_detection = self.match_yolo_detection(
                        candidate['angle'],
                        detections
                    )

                    # 같은 방향에 사람이 있고 거리가 12cm 이하인지 확인
                    if (
                        matched_detection is not None
                        and matched_detection['class_name'].strip().lower() == 'person'
                        and candidate['distance'] <= PERSON_STOP_DISTANCE
                    ):
                        person_obstacle = (candidate, matched_detection)
                        break


            # ==================================
            # 사람 정지 처리
            # ==================================

            if person_obstacle is not None:

                candidate, person_detection = person_obstacle

                self.person_stop_active = True

                # 로봇 즉시 정지
                self.publish_cmd(0.0, 0.0)

                # 1초 간격으로 로그 출력
                if now - self.last_person_log_time >= 1.0:

                    self.get_logger().warn(
                        f'[PERSON STOP] '
                        f'Distance: {candidate["distance"]:.2f} m | '
                        f'Angle: {math.degrees(candidate["angle"]):.1f} deg | '
                        f'Confidence: {person_detection["confidence"]:.2f}'
                    )

                    self.last_person_log_time = now

                return


            # 사람 정지 조건 해제
            if self.person_stop_active:

                if not detection_fresh:
                    self.publish_cmd(0.0, 0.0)
                    return
                self.person_stop_active = False
                if self.avoid_state not in ('FORWARD', 'BLOCKED'):
                    if self.odom is not None:
                        x, y, yaw, _ = self.odom
                        self.reset_progress(x, y, yaw, time.monotonic())
                    self.request_replan('Person cleared')

                self.get_logger().info(
                    '[PERSON CLEARED] Resume obstacle avoidance'
                )

            # ==================================
            # 타깃 연속성 기반 장애물 선택
            # ==================================

            # 가장 가까운 장애물
            nearest_obstacle = min(
                obstacle_candidates,
                key=lambda item: item['distance']
            )

            selected_obstacle = nearest_obstacle

            # 이전 타깃이 존재하면 연속성 확인
            if self.previous_target_angle is not None:

                previous_target = min(
                    obstacle_candidates,
                    key=lambda item: abs(
                        math.degrees(
                            normalize_angle(
                                item['angle'] - self.previous_target_angle
                            )
                        )
                    )
                )

                angle_difference = abs(
                    math.degrees(
                        normalize_angle(
                            previous_target['angle'] - self.previous_target_angle
                        )
                    )
                )

                distance_difference = abs(
                    previous_target['distance'] - self.previous_target_distance
                )

                same_target = (
                    angle_difference <= TRACKING_ANGLE_THRESHOLD_DEG
                    and distance_difference <= TRACKING_DISTANCE_THRESHOLD
                )

                if same_target:

                    # 기존 타깃을 유지하되,
                    # 새로운 장애물이 충분히 가까우면 타깃 전환
                    if (
                        nearest_obstacle['distance']
                        < previous_target['distance'] - TARGET_SWITCH_DISTANCE_MARGIN
                    ):
                        selected_obstacle = nearest_obstacle
                    else:
                        selected_obstacle = previous_target

            # 선택된 장애물의 각도와 거리 가져오기
            obstacle_angle = selected_obstacle['angle']
            obstacle_distance = selected_obstacle['distance']

            # ==================================
            # 타깃 전환 여부 확인
            # ==================================

            target_switched = False

            if self.previous_target_angle is not None:

                angle_difference = abs(
                    math.degrees(
                        normalize_angle(
                            obstacle_angle - self.previous_target_angle
                        )
                    )
                )

                distance_difference = abs(
                    obstacle_distance - self.previous_target_distance
                )

                if (
                    angle_difference > TRACKING_ANGLE_THRESHOLD_DEG
                    or distance_difference > TRACKING_DISTANCE_THRESHOLD
                ):
                    target_switched = True

            # 새로운 타깃이면 기존 EMA 초기화
            if target_switched:
                self.filtered_angle = None
                self.filtered_distance = None

                self.get_logger().info(
                    'Target Switched - EMA Reset'
                )

            # 시간적 안정화 적용
            obstacle_angle, obstacle_distance = self.apply_temporal_filter(
                obstacle_angle,
                obstacle_distance
            )

            # ==================================
            # 이전 타깃 정보 갱신
            # ==================================

            self.previous_target_angle = obstacle_angle
            self.previous_target_distance = obstacle_distance

            # YOLO 탐지 결과가 오래되었으면 객체 분류 없이 LiDAR 장애물로 처리
            matched_detection = None
            if detection_fresh:
                matched_detection = self.match_yolo_detection(
                    obstacle_angle,
                    detections
                )

            if matched_detection is not None:
                object_name = matched_detection['class_name']
                confidence = matched_detection['confidence']
                yolo_status = f'{object_name} ({confidence:.2f})'
            else:
                object_name = 'Unknown'
                yolo_status = 'Unclassified obstacle'

            # 최종 타깃 각도 발행: 로봇 기준 전방 0도, 오른쪽 양수
            angle_msg = Float32()
            angle_msg.data = float(math.degrees(obstacle_angle))
            self.angle_pub.publish(angle_msg)

            # 거리 발행
            distance_msg = Float32()
            distance_msg.data = float(obstacle_distance)
            self.distance_pub.publish(distance_msg)

            # 로봇 기준 좌표 계산
            point = PointStamped()
            point.header.stamp = self.get_clock().now().to_msg()
            point.header.frame_id = scan.header.frame_id

            # PointStamped는 scan.header.frame_id(LiDAR 프레임)이므로
            # 로봇 기준 각도가 아닌 LiDAR 원본 각도로 좌표를 계산
            obstacle_lidar_angle = robot_to_lidar_angle(obstacle_angle)
            point.point.x = obstacle_distance * math.cos(obstacle_lidar_angle)
            point.point.y = obstacle_distance * math.sin(obstacle_lidar_angle)
            point.point.z = 0.0

            self.point_pub.publish(point)
            self.target_valid = True

            # YOLO 클래스와 관계없이 LiDAR 장애물의 각도/거리로 회피
            self.control_obstacle(obstacle_angle, obstacle_distance)

            self.get_logger().info(
                f'Nearest LiDAR Obstacle | '
                f'Angle: {math.degrees(obstacle_angle):.1f} deg | '
                f'Distance: {obstacle_distance:.2f} m | '
                f'YOLO: {yolo_status} | '
                f'Cluster Points: {len(selected_obstacle["cluster"])}'
            )


    # ==========================================
    # 5. 메인 실행
    # ==========================================

    def main(node_class):
        rclpy.init(signal_handler_options=SignalHandlerOptions.NO)
        node = node_class()
        executor = SingleThreadedExecutor()
        executor.add_node(node)
        thread = threading.Thread(target=executor.spin, daemon=True)
        thread.start()
        # 12-22 사본: 계획기 주기 측정(동작은 안 바꿈). 2 s마다 요약, 0.15 s 넘는 주기는 바로 남긴다. V424_LOOP_LOG=0이면 끔
        loop_log = os.getenv('V424_LOOP_LOG', '1') == '1'
        loop_stat = {'t0': time.monotonic(), 'n': 0, 'work': 0., 'work_max': 0., 'gap_max': 0., 'slow': 0}
        last_start = None
        try:
            while rclpy.ok():
                start = time.monotonic()
                gap = 0. if last_start is None else start-last_start
                last_start = start
                if getattr(node, 'straight', None) is not None:
                    node.final_tick()
                    kind = 'final'
                else:
                    ds = node.refresh_vision()
                    if ds is None:
                        node.hold_dynamic('Vision input stale')
                        kind = 'stale'
                    else:
                        node.process_fusion(ds)
                        kind = 'fusion'
                work = time.monotonic()-start
                if loop_log:
                    st = loop_stat
                    st['n'] += 1; st['work'] += work
                    st['work_max'] = max(st['work_max'], work); st['gap_max'] = max(st['gap_max'], gap)
                    if gap > .15:
                        st['slow'] += 1
                        node.get_logger().warn(f'[V424 LOOP SLOW] gap={gap*1000:.0f}ms work={work*1000:.0f}ms '
                                               f'kind={kind} state={getattr(node, "avoid_state", "?")}')
                    if start-st['t0'] >= 2.0:
                        node.get_logger().info(
                            f'[V424 LOOP] {st["n"]} cycles/{start-st["t0"]:.1f}s work_mean={st["work"]/st["n"]*1000:.0f}ms '
                            f'work_max={st["work_max"]*1000:.0f}ms gap_max={st["gap_max"]*1000:.0f}ms slow={st["slow"]}')
                        loop_stat.update(t0=start, n=0, work=0., work_max=0., gap_max=0., slow=0)
                time.sleep(.02 if kind == 'final' else .05)
        except KeyboardInterrupt:
            pass
        finally:
            node.publish_cmd(0.,0.)
            executor.shutdown()
            thread.join()
            node.destroy_node()
            if rclpy.ok(): rclpy.shutdown()

    return SimpleNamespace(**locals())


# ── 측면 회피 계획 ────────────────────────────────────────
@cache
def _planner_v49():
    """V4.9 supervised side planner. Dry run by default."""
    import math
    import time
    import os
    base = _planner_v43()
    evaluate = _side_geometry_v48().evaluate
    RADIUS = _side_geometry_v48().RADIUS
    Candidate = _side_policy424().Candidate
    ChangeGate = _side_policy424().ChangeGate
    direction = _side_policy424().direction
    select_candidate = _side_policy424().select_candidate
    SWITCH_COST = _side_policy424().SWITCH_COST

    SIDE_CLEARANCE=.20
    STEP_TIME=1.0
    SIDE_TIMEOUT=45.0
    PROGRESS_TIMEOUT=8.0
    class SidePlanner(base.SensorFusion):
        def __init__(self):
            super().__init__()
            self.side_heading=None
            self.side_sign=0
            self.last_turn=0
            self.change_gate=ChangeGate()
            self.side_done=False
            self.side_active=False
            self.last_side_log=0.
            self.side_started=None
            self.progress_pose=None
            self.progress_at=None
            self.side_aborted=False
            self.get_logger().info(f'[V49] DRY_RUN={base.DRY_RUN} | side clearance=0.20 m')

        def side_log(self,msg):
            if time.monotonic()-self.last_side_log>=.5:
                self.get_logger().info(msg)
                self.last_side_log=time.monotonic()

        def static_command_clear(self, points, v, w):
            # Check continuous command over the full prediction horizon plus braking allowance.
            if not v:
                return self.rotation_clear(points, math.degrees(w*2.0))
            travel=v*2.0+base.BRAKE_ALLOWANCE
            if w:
                return all(self.arc_metrics(points,w/v*f,travel)[0] for f in (.95,1.,1.05))
            return self.path_clear(points,0,travel)

        def command_safe(self, v, w):
            if not self.sensors_ready() or self.dynamic_path is None:
                return False
            pts,age,receipt=self.dynamic_path
            age+=time.monotonic()-receipt
            if not 0<=age<=.3:
                return False
            points=self.footprint_points()
            if points is None or not self.static_command_clear(points,v,w):
                return False
            result=evaluate(self.odom[:3],pts,age,v,w,2-age)
            return result is not None and result[0]>RADIUS+.01

        def publish_cmd(self, linear, angular):
            if linear or angular:
                ds=self.refresh_vision()
                if (self.side_done or self.side_aborted or ds is None or
                    not self.dynamic_ready(ds) or not self.command_safe(linear,angular)):
                    linear=angular=0.
                    self.side_log('[V49 HOLD] final command rejected')
            # Parent checks the same continuous command again; no scaling needed
            # when the stricter clearance test above passes.
            super().publish_cmd(linear,angular)

        def watchdog_tick(self):
            super().watchdog_tick()
            now=time.monotonic()
            data=self.dynamic_data.copy()
            if self.cmd_pub is not None and base.rclpy.ok():
                if (self.side_done or self.side_aborted or any(k not in data or now-data[k][1]>.3 for k in ('path','track','valid')) or
                    not data['track'][0].data or not data['valid'][0].data):
                    with self.command_lock:
                        self.cmd_pub.publish(base.Twist())

        def control_obstacle(self, angle, distance):
            if self.side_done or self.side_aborted or self.dynamic_path is None:
                self.publish_cmd(0,0); return
            if not self.sensors_ready():
                self.publish_cmd(0,0); return
            points=self.footprint_points()
            if points is None:
                self.publish_cmd(0,0); return
            x,y,h,_=self.odom
            pts,age,receipt=self.dynamic_path
            age+=time.monotonic()-receipt
            if not 0<=age<=.3:
                self.publish_cmd(0,0); return
            person=[float(__import__('numpy').interp(age,[i*.1 for i in range(21)],pts[:,j])) for j in (0,1)]
            if math.hypot(person[0]-x,person[1]-y)<=base.PERSON_STOP_DISTANCE:
                if not base.DRY_RUN: self.side_aborted=True
                self.side_log('[SIDE STOP] person within 0.12 m'); self.publish_cmd(0,0); return
            if not self.side_active:
                if self.avoid_state=='FORWARD' and distance>=base.AVOID_DISTANCE and self.path_clear(points,0,base.FORWARD_LOOKAHEAD) and self.dynamic_ttc(command=(base.LINEAR_SPEED,0.)) is None:
                    self.publish_cmd(self.guarded_speed(points,base.FORWARD_LOOKAHEAD,base.LINEAR_SPEED),0); return
                self.get_logger().info(f'[V424 SIDE ENTER] obstacle={distance:.3f} straight_clear={self.path_clear(points,0,base.FORWARD_LOOKAHEAD)} straight_ttc={self.dynamic_ttc(command=(base.LINEAR_SPEED,0.))} prior={self.avoid_state}')
                self.side_active=True
                self.side_heading=self.reference_yaw if self.reference_yaw is not None else h
                self.side_sign=0
                self.last_turn=0
                self.change_gate.reset()
                self.avoid_state='PERSON_SIDE'
                self.side_started=time.monotonic()
                self.progress_at=self.side_started
                self.progress_pose=(x,y,h)
            now=time.monotonic()
            px,py,ph=self.progress_pose
            if math.hypot(x-px,y-py)>=.01 or abs(base.normalize_angle(h-ph))>=math.radians(2):
                self.progress_at=now
                self.progress_pose=(x,y,h)
            if now-self.side_started>SIDE_TIMEOUT or (not base.DRY_RUN and now-self.progress_at>PROGRESS_TIMEOUT):
                self.side_aborted=True
                self.avoid_state='PERSON_SIDE_ABORT'
                self.side_log('[SIDE ABORT] timeout or no odometry progress; restart required')
                self.publish_cmd(0,0); return
            ref=self.side_heading; c,s=math.cos(ref),math.sin(ref)
            def relative(ex,ey,px,py):
                return c*(ex-px)+s*(ey-py),-s*(ex-px)+c*(ey-py)
            longitudinal,lateral=relative(x,y,*person)
            if self.side_done or (abs(longitudinal)<=.05 and abs(lateral)>=SIDE_CLEARANCE):
                self.side_done=True; self.avoid_state='PERSON_SIDE_HOLD'
                self.side_log('[SIDE HOLD] side target reached; waiting for final gate')
                self.publish_cmd(0,0); return
            # Bind the decision to the exact path used to score all candidates.
            gate = getattr(self, 'fresh_gate', None)
            snapshot = (gate.epoch, gate.last) if gate else (None, None)
            candidates=[]; rejected_static=0; rejected_dynamic=0
            for v,w in [(0.,-.35),(0.,.35)]+[(v,w) for v in (.03,.05) for w in (-.35,-.20,0.,.20,.35)]:
                ok=self.static_command_clear(points,v,w)
                if not ok: rejected_static+=1; continue
                full=evaluate((x,y,h),pts,age,v,w,2-age)
                result=evaluate((x,y,h),pts,age,v,w,STEP_TIME)
                if full is None or full[0]<=RADIUS+.01 or result is None or result[0]<=RADIUS+.01:
                    rejected_dynamic+=1; continue
                margin,(ex,ey,eh)=result
                import numpy as np
                future=[float(np.interp(age+STEP_TIME,np.arange(21)*.1,pts[:,j])) for j in (0,1)]
                a,b=relative(ex,ey,*future)
                # Do not plan beyond the person's side plane (5 cm tolerance).
                if a>.05: continue
                for sign in (-1,1):

                    # Goal is a lateral offset from the predicted person, not a pass.
                    target_x=future[0]-s*sign*SIDE_CLEARANCE
                    target_y=future[1]+c*sign*SIDE_CLEARANCE
                    desired=math.atan2(target_y-ey,target_x-ex)
                    score=-math.hypot(target_x-ex,target_y-ey)-.035*abs(base.normalize_angle(desired-eh))+.4*min(margin,.35)
                    if self.side_sign and sign!=self.side_sign: score-=SWITCH_COST
                    candidates.append(Candidate(score,v,w,sign,margin,a,b,full[0]))
            if not candidates:
                self.change_gate.reset()
                self.side_log(f'[SIDE HOLD] no candidate static_reject={rejected_static} dynamic_reject={rejected_dynamic}')
                self.publish_cmd(0,0); return
            choice=select_candidate(candidates)
            score,v,w,sign,margin,a,b,full_margin=choice
            # Reject a stale decision. The next tick will plan from the new path.
            ds=self.refresh_vision()
            if (ds is None or not self.dynamic_ready(ds) or not self.sensors_ready()
                    or (gate and snapshot != (gate.epoch, gate.last))
                    or not self.command_safe(v,w)):
                self.change_gate.reset()
                self.publish_cmd(0,0); return
            label = {0:'NONE',-1:'RIGHT',1:'LEFT'}
            changing = self.side_sign and sign != self.side_sign
            reversing = self.last_turn * direction(w) < 0
            if gate and not self.change_gate.allow(self.side_sign, self.last_turn, sign, w, *snapshot):
                self.reason = 'confirm_side_change'
                self.get_logger().info(
                    f'[V424 SIDE WAIT] {label[self.side_sign]}->{label[sign]} '
                    f'w={w:.3f} samples={self.change_gate.count} speed=0', throttle_duration_sec=.1)
                self.publish_cmd(0,0); return
            if self.side_sign != sign or reversing:
                cause = 'confirmed' if changing or reversing else 'initial'
                self.get_logger().info(
                    f'[V424 SIDE CHANGE] {label[self.side_sign]}->{label[sign]} '
                    f'reason={cause} reverse={reversing} samples={self.change_gate.count} '
                    f'w={w:.3f} score={score:.5f} Dmin={margin:.3f} full={full_margin:.3f}')
            self.change_gate.reset()
            self.side_sign=sign
            if base.DRY_RUN and w:
                self.last_turn = direction(w)
            self.side_log(f'[SIDE PLAN] side={"LEFT" if sign>0 else "RIGHT"} v={v:.3f} w={w:.3f} Dmin={margin:.3f} full={full_margin:.3f} endpoint_long={a:.3f} endpoint_lat={b:.3f} candidates={len(candidates)} static_reject={rejected_static} dynamic_reject={rejected_dynamic}')
            # Parent also checks continuous command TTC; may conservatively reject.
            self.publish_cmd(v,w)

    return SimpleNamespace(**locals())


# ── 최종 주행 상태 전환 ────────────────────────────────────────
@cache
def _planner_v424():
    import threading
    finish = _finish424()
    ExitEvidence = _crossing424().ExitEvidence
    intrusion = _crossing424().intrusion
    import os
    import socket
    PACKET = _guard424().PACKET
    LEASE = _guard424().LEASE
    ACQUIRE = _guard424().ACQUIRE
    DIST_LIMIT = _guard424().DIST_LIMIT
    ODOM_YAW_LIMIT = _guard424().ODOM_YAW_LIMIT
    ODOM_STOPS = _guard424().ODOM_STOPS
    import json
    import math
    import time
    import numpy as np
    base = _planner_v43()
    SidePlanner = _planner_v49().SidePlanner
    direction = _side_policy424().direction
    from std_msgs.msg import String
    FreshGate = _recovery_v413().FreshGate

    LIVE = os.getenv('AMR_ENABLE_MOTION')=='1' and 'V424_CHANNEL' in os.environ
    # 12-22 사본: 사람이 완료 문 각도(finish.ANGLE)를 넘은 뒤 추적을 잃으면(카메라 시야 밖으로 나감) 라이다만으로
    # 10 cm 직진한다. 각도를 넘은 지 LOST_FINISH_WINDOW_S 안이고, 직진 자리 라이다 검사(swept_body · front_gap ·
    # footprint)를 0.3 s 동안 통과해야 한다. 직진 중 검사(final_tick)는 원본 그대로. V424_LOST_FINISH=0이면 원본 동작
    LOST_FINISH = os.getenv('V424_LOST_FINISH', '1') == '1'
    LOST_FINISH_WINDOW_S = 1.5
    # 12-22 사본: 첫 움직임 허락(can_start) 범위. 원본은 사람이 0.18 ~ 0.50 m, 정면 ±31.8°(cos 0.85) 안일 때만.
    # dyn_switch가 사람 상자 0.6 m · 옆 0.3 m 안에서 Nav를 먼저 멈추므로 그 범위에서도 출발하게 넓힌다.
    # V424_START_MAX_M=0.50 V424_START_COS=0.85면 원본
    START_MAX_M = float(os.getenv('V424_START_MAX_M', '0.60'))
    START_COS = float(os.getenv('V424_START_COS', '0.50'))
    if base.DRY_RUN != (not LIVE):
        raise RuntimeError("planner mode mismatch")
    StaticPlanner = base.SensorFusion
    SEARCH_LOOKAHEAD = .05  # rolling swept-footprint check, NOT a travel limit
    SEARCH_SPEED = .02
    # Only sensor timing/readiness failures may be revalidated. Never clear an
    # obstacle, nonempty scene, explicit pairing mismatch or drift latch.
    SEARCH_TRANSIENT = frozenset({
        'sensor_update', 'scan_or_odom_stale', 'pair_or_sensor_stale',
        'await_synced_empty_frame', 'odom_scan_vision_stamp_or_frame', 'vision_stale',
    })

    class RecoveryPlanner(SidePlanner):
        def __init__(self):
            self.sensor_lock = threading.RLock()
            self.late_enabled = os.getenv('AMR_LATE_PERSON','1') == '1'
            self.empty_gate = finish.Dwell()
            self.sighting = self.searching = False
            self.search_stop = ''
            self.search_begin = None
            self.search_started = False
            self.dwell = finish.Dwell()
            self.crossing = ExitEvidence()
            self.finish_route = None
            self.confirm_route = None
            self.straight = self.terminal = None
            self.angle_passed_at = None      # 12-22 완료 문 각도를 마지막으로 넘은 시각
            self.lost_dwell = finish.Dwell()  # 12-22 추적을 잃은 뒤 라이다 확인 0.3 s
            super().__init__()
            self.channel = socket.socket(fileno=int(os.environ['V424_CHANNEL'])) if LIVE else None
            if LIVE:
                self.channel.setblocking(False)
            self.armed = not LIVE
            self.arm_pending = False
            self.started = False
            self.first_lock = False
            self.acquire_since = None
            self.acquire_trace = None
            self.arm_path_ns = 0
            self.reason = 'startup'
            self.odom_ns = 0
            self.trace_at = 0.
            self.last_reason = ''
            self.start_pose = None
            self.pose_trace_at = None
            self.front_gap_m = None
            self.start_distance = None
            self.health_snapshot = None
            self.fresh_gate = FreshGate()
            self.recovery_hold = False
            self.create_subscription(String,T('/human_tracking/measurement_health'),self.on_health,10)
            self.get_logger().info(f'[V424 START] LIVE={LIVE} | single person | SIDE + 10cm')

        def vision_callback(self, msg):
            # Keep one-frame sightings even if a newer empty frame arrives between ticks.
            with self.sensor_lock:
                old = self.vision
                super().vision_callback(msg)
                if not self.late_enabled:
                    return
                if self.vision is old:
                    self.vision = None
                    self.halt_search('invalid_vision')
                    return
                ds, ns, _ = self.vision
                if any(d['class_name'].strip().lower() == 'person' for d in ds):
                    self.sighting = True
                if ds:
                    self.empty_gate.reset()
                    if self.searching:
                        self.search_stop = 'object_observed'

        def halt_search(self, reason):
            self.empty_gate.reset()
            if self.searching and self.search_started and not self.search_stop:
                if reason in SEARCH_TRANSIENT:
                    if self.search_begin is not None:
                        self.get_logger().info(f'[V424 SEARCH HOLD] {reason}; revalidate empty scene')
                    self.search_begin = None
                else:
                    self.search_stop = reason

        def sensor_arm_tick(self):
            """Authorize the trial only. No target or clear-scene inference in READY."""
            with self.sensor_lock:
                now = time.monotonic()
                ttl = min(LEASE, self.remaining())
                ds = self.refresh_vision()
                ready = (ttl > .01 and ds is not None and self.odom is not None
                         and self.odom_ns > 0 and self.footprint_points() is not None)
                try:
                    if self.channel.recv(16) == b'GO':
                        self.arm_pending = True
                except BlockingIOError:
                    pass
                if self.arm_pending and ready:
                    self.armed = True
                    self.arm_pending = False
                    self.start_pose = self.odom[:3]
                    self.arm_path_ns = self.vision[1]
                    self.fresh_gate.reset()
                    self.empty_gate.reset()
                    self.person_seen = self.sighting = any(
                        d['class_name'].strip().lower() == 'person' for d in ds)
                    self.searching = not self.person_seen
                    self.search_begin = None
                    self.search_started = False
                    self.search_stop = ''
                    self.arm_stamps = (self.vision[1], self.scan_ns(), self.odom_ns)
                    route = 'ACQUIRE' if self.person_seen else 'CHECK_CLEAR'
                    self.get_logger().info(f'[V424 GO] {route} speed=0')
                    ready = False
                elif self.arm_pending:
                    self.get_logger().warn('[V424 STARTUP WAIT] sensor readiness changed; zero speed',
                                           throttle_duration_sec=.5)
                    ready = False
                self.channel.send(PACKET.pack(now,now+max(0.,ttl),0.,0.,ready))

        def scan_ns(self):
            t = self.scan_data.header.stamp
            return t.sec*10**9 + t.nanosec

        def empty_tick(self, detections):
            """Only reachable before the first sighting in explicitly enabled trials."""
            with self.sensor_lock:
                if not self.late_enabled or self.person_seen:
                    return False
                if self.vision is None or self.odom is None:
                    self.halt_search('sensor_update')
                    self.publish_cmd(0.,0.)
                    return True
                if self.sighting or any(d['class_name'].strip().lower()=='person' for d in detections):
                    self.person_seen = True
                    self.empty_gate.reset()
                    if not self.searching:
                        if not LIVE:
                            self.get_logger().info('[V424 ACQUIRE] dry run; first person observation')
                        return False
                    self.searching = False
                    self.fresh_gate.reset()
                    self.dynamic_path = None
                    self.arm_path_ns = max(self.arm_path_ns, self.vision[1])
                    self.reason = 'first_sighting'
                    self.get_logger().info('[V424 ACQUIRE] stop; require fresh fused target and two predictions')
                    self.publish_cmd(0.,0.)
                    return True
                if LIVE and self.armed and not self.searching:
                    return False
                now = time.monotonic()
                ready = False
                v = 0.
                pose = self.odom
                hs = self.health_snapshot
                if LIVE and self.armed:
                    limit = self.pose_limit(pose)
                    if limit:
                        self.search_stop = 'search_trial_distance' if limit == b'ODOM_DIST' else 'search_trial_yaw'
                        self.stop_for_pose(limit, now)
                        return True
                why, ttl, stamp = self.finish_sensors(now, SEARCH_LOOKAHEAD)
                if not why and (detections or self.refresh_vision()!=[]):
                    why = 'scene_not_empty'
                if not why and (not hs or hs[0]['valid'] or hs[0].get('mode')!='EMPTY_SYNC'
                                or not 0 <= now-hs[1] < .30):
                    why = 'await_synced_empty_frame'
                # Check synchronization of the actual pair used by the tracker.
                # A newer, independently arriving frame need not match the prior scan.
                if not why:
                    frame = self.vision[1]
                    pair_scan = hs[0].get('stamp_ns')
                    pair_frame = hs[0].get('frame_ns')
                    if (type(pair_frame) is not int or type(pair_scan) is not int
                            or min(pair_frame,pair_scan)<=0 or abs(pair_scan-pair_frame)>150_000_000):
                        why = 'pair_mismatch'
                    else:
                        ns = self.get_clock().now().nanoseconds
                        ages = [(ns-t)*1e-9 for t in (pair_frame,pair_scan)]
                        ttl = min(ttl, self.remaining(), .30-max(ages),
                                  .30-(now-hs[1]), .30-(now-self.vision[2]))
                        if min(ages)<0 or ttl <= .01:
                            why = 'pair_or_sensor_stale'
                if not why and any(x>=0 and x<base.ROBOT_LENGTH/2+.20 and abs(y)<.11
                                   for x,y in self.footprint_points()):
                    why = 'approach_clearance'
                if why:
                    self.halt_search(why)
                elif self.search_begin is None:
                    if LIVE and not all(a>b for a,b in zip((min(frame,pair_frame),
                                min(stamp,pair_scan),self.odom_ns),self.arm_stamps)):
                        why = 'await_post_arm_sensors'
                    else:
                        ready = self.empty_gate.update(now,pair_scan,pair_frame)
                        if not ready:
                            why = 'validating_empty_scene'
                        elif LIVE and self.searching and not self.search_stop:
                            self.search_begin = now
                            action = 'resume' if self.search_started else 'start'
                            self.search_started = True
                            self.get_logger().info(f'[V424 SEARCH] {action} 0.020 m/s; continuous within trial limits')
                if LIVE and self.armed and self.searching and self.search_begin is not None and not self.search_stop and not why:
                    x,y = finish.relative(self.start_pose,pose)
                    dh = base.normalize_angle(pose[2]-self.start_pose[2])
                    if x<-.003 or abs(y)>.008 or abs(dh)>math.radians(5):
                        self.side_aborted = True
                        self.halt_search('search_drift')
                    else:
                        v = SEARCH_SPEED
                if not LIVE and ready:
                    v = SEARCH_SPEED
                detail = self.search_stop or why or ('forward' if v else 'empty_clear')
                if LIVE:
                    # Never outlive a sensor's lease, including computation time.
                    if now+ttl<=time.monotonic():
                        ready=False
                        v=0.
                    self.channel.send(PACKET.pack(now,now+(ttl if v else LEASE),v,0.,False))
                if now-self.trace_at>=.3 or detail!=self.last_reason:
                    self.trace_at=now
                    self.last_reason=detail
                    mode = 'DRY' if not LIVE else ('SEARCH' if self.armed else 'WAIT')
                    self.get_logger().info(f'[V424 EMPTY] {mode} ready={ready} v={v:.3f} reason={detail}')
                return True

        def on_health(self, msg):
            try:
                d = json.loads(msg.data)
                if type(d['valid']) is not bool:
                    raise ValueError('invalid boolean')
                if type(d['stamp_ns']) is not int or type(d['epoch_ns']) is not int:
                    raise ValueError('invalid stamp')
                self.health_snapshot = (d,time.monotonic())
            except (ValueError,TypeError,KeyError):
                self.health_snapshot = None

        def prediction_hold(self, reason='vision_stale'):
            self.change_gate.reset()
            self.crossing.reset()
            self.dwell.reset()
            self.halt_search(reason)
            self.reason = reason
            self.dynamic_path = None
            self.fresh_gate.reset()
            if self.person_seen:
                self.recovery_hold = True
            return False

        def dynamic_ready(self, detections):
            now = time.monotonic()
            self.person_count = sum(d['class_name'].strip().lower() == 'person' for d in detections)
            if self.person_count:
                self.person_seen = True
                self.clear_since = None
            self.dynamic_path = None
            if self.person_count > 1:
                return self.prediction_hold('multiple_people')
            if not self.person_seen:
                return self.prediction_hold('await_person')
            data = self.dynamic_data.copy()
            hs = self.health_snapshot
            if hs is None or not hs[0]['valid']:
                return self.prediction_hold('health_missing_or_false')
            for key in ('path','track','valid'):
                if key not in data or not 0 <= now-data[key][1] <= .3:
                    return self.prediction_hold(key+'_receipt_stale')
            if not data['track'][0].data or not data['valid'][0].data:
                return self.prediction_hold('kf_or_path_false')
            p = data['path'][0]
            ns = p.header.stamp.sec*10**9 + p.header.stamp.nanosec
            now_ns = self.get_clock().now().nanoseconds
            if ns <= self.arm_path_ns:
                return self.prediction_hold("waiting_post_arm_path")
            age = (now_ns-ns)*1e-9
            if p.header.frame_id != 'odom' or len(p.poses)!=21 or not 0 <= age <= .3:
                return self.prediction_hold(f'path_age_or_shape age={age:.3f}')
            pts = np.array([(z.pose.position.x,z.pose.position.y) for z in p.poses],dtype=float)
            if not np.isfinite(pts).all():
                return self.prediction_hold('invalid_path_points')
            h, receipt = hs
            if not self.fresh_gate.accept(now_ns,ns,h['stamp_ns'],h['epoch_ns'],now-receipt):
                self.reason = (f'gate count={self.fresh_gate.count} age={age:.3f} '
                               f'obs_delta_ms={(ns-h["stamp_ns"])/1e6:.1f} receipt={now-receipt:.3f}')
                self.recovery_hold = True
                return False
            self.dynamic_path = (pts,age,now)
            if self.armed and not self.first_lock:
                self.first_lock = True
                self.get_logger().info('[V424 FIRST LOCK] two fresh predictions; standard hold limit 2s')
            self.reason = 'plan_or_clearance'
            if self.recovery_hold:
                self.get_logger().info('[V424 TRACK READY] two distinct fresh KF predictions; replanning from current pose')
                if self.side_active and self.odom is not None:
                    # Preserve side/direction and absolute 45 s timeout, not the old command.
                    self.progress_pose = self.odom[:3]
                    self.progress_at = now
                self.recovery_hold = False
            return True

        def hold_dynamic(self, reason):
            self.change_gate.reset()
            self.crossing.reset()
            self.dwell.reset()
            if reason == 'Vision input stale':
                self.prediction_hold()
            if self.person_seen:
                self.recovery_hold = True
                self.get_logger().warn(f'[V424 TRACK HOLD] {self.reason}',
                                       throttle_duration_sec=.5)
            super().hold_dynamic(reason)

        def scan_callback(self, msg):
            with self.sensor_lock:
                super().scan_callback(msg)

        def odom_callback(self, msg):
            with self.sensor_lock:
                self.checked_odom(msg)

        def finish_sensors(self, now, remaining):
            """Caller holds sensor_lock. TTL uses both local receipt and ROS stamp."""
            scan, pose = self.scan_data, self.odom
            if pose is None or not finish.scan_ok(scan):
                return 'scan_or_odom_invalid', 0., 0
            scan_ns = scan.header.stamp.sec*10**9 + scan.header.stamp.nanosec
            ros_ns = self.get_clock().now().nanoseconds
            ages = [now-pose[3], now-self.last_scan_time,
                    (ros_ns-self.odom_ns)*1e-9, (ros_ns-scan_ns)*1e-9]
            ttl = min(LEASE, .30-max(ages))
            if min(ages)<-.03 or ttl<=0 or min(scan_ns,self.odom_ns)<=0:
                return 'scan_or_odom_stale', 0., scan_ns
            points = self.footprint_points()
            self.front_gap_m = None
            reason = finish.clearance(points, base.ROBOT_LENGTH, base.ROBOT_WIDTH,
                                      base.BRAKE_ALLOWANCE, remaining)
            if reason == 'front_gap':
                edge = base.ROBOT_WIDTH/2 + finish.BUFFER
                self.front_gap_m = min((x-base.ROBOT_LENGTH/2 for x,y in points
                                       if abs(y)<=edge and x>=base.ROBOT_LENGTH/2),default=None)
            if not reason and not self.path_clear(points, 0, remaining+base.BRAKE_ALLOWANCE):
                reason = 'footprint_blocked'
            return reason, ttl, scan_ns

        def qualify(self, distance=None):
            with self.sensor_lock:
                now = time.monotonic()
                pose = self.odom
                passing = not self.side_active
                route = 'PASS_CLEAR' if passing else 'SIDE'
                if self.confirm_route != route:
                    self.dwell.reset()
                    self.confirm_route = route
                if (self.side_aborted or self.person_stop_active
                        or self.recovery_hold or pose is None or not self.sensors_ready()
                        or not self.fresh_gate.last or (LIVE and not self.started)):
                    self.dwell.reset()
                    return False
                health = self.health_snapshot
                if (not health or not health[0]['valid'] or health[0]['epoch_ns'] != self.fresh_gate.epoch
                        or not 0 <= now-health[1] <= .3
                        or any(not self.dynamic_data[k][0].data for k in ('track','valid'))):
                    self.dwell.reset()
                    self.hold_dynamic('lost before handoff')
                    return True
                if passing:
                    # The straight exit must never preempt a turn or an unsafe command.
                    if (distance is None or self.avoid_state!='FORWARD' or not self.first_lock
                            or self.side_done or not distance>=base.AVOID_DISTANCE
                            or self.dynamic_ttc(command=(base.LINEAR_SPEED,0.)) is not None
                            or not self.command_safe(base.LINEAR_SPEED,0.)):
                        self.dwell.reset()
                        self.crossing.reset()
                        return False
                    ok, detail = self.crossing.check(pose,self.dynamic_path,now,
                                                     self.fresh_gate.last,self.fresh_gate.epoch)
                else:
                    self.crossing.reset()
                    ok, detail = finish.predict(pose, self.dynamic_path, now)
                    if ok or detail == 'predicted_clearance':
                        self.angle_passed_at = now   # 12-22 각도는 넘음(틈은 아직일 수 있음)
                if ok:
                    reason, ttl, scan_ns = self.finish_sensors(now, finish.DIST)
                    if not reason and passing and intrusion(self.footprint_points(),base.ROBOT_LENGTH/2):
                        reason = 'pass_corridor_occupied'
                    if reason:
                        ok, detail = False, reason
                if not ok:
                    self.dwell.reset()
                    tag = 'PASS WAIT' if passing else 'GATE WAIT'
                    if detail == 'front_gap' and self.front_gap_m is not None:
                        detail += f' measured_m={self.front_gap_m:.3f} required_m={finish.FRONT_GAP:.3f}'
                    self.get_logger().info(f'[V424 {tag}] '+detail, throttle_duration_sec=.3)
                    return False
                # Stop while qualifying. A lost prediction resets this interval.
                self.change_gate.reset()
                self.reason = 'confirming_final'
                self.publish_cmd(0.,0.)
                if self.dwell.first is None:
                    self.get_logger().info(f'[V424 CONFIRM] route={route} '+detail)
                if self.dwell.update(now, scan_ns, self.fresh_gate.last):
                    self.finish_route = route
                    self.straight = finish.Straight(pose, self.odom_ns, now)
                    self.avoid_state = 'FINAL_FORWARD'
                    self.get_logger().info(f'[V424 FINAL_FORWARD] route={route} '+detail+f' target={finish.DIST:.3f} m')
                return True

        def terminate_trial(self, result):
            self.terminal = result
            self.get_logger().info(f'[V424 RESULT] {result} forward={self.straight.progress:.4f} m route={self.finish_route}')
            if LIVE:
                now = time.monotonic()
                self.channel.send(PACKET.pack(now,now,0.,0.,False))
                code = next((k for k,v in ODOM_STOPS.items() if v == result), None)
                self.channel.send(code or (b'DONE' if result=='DONE' else b'ABORT'))

        def final_tick(self):
            # Only the supervisor publishes Twist. No vision/KF gate in this state.
            if self.terminal:
                return
            with self.sensor_lock:
                now = time.monotonic()
                pose = self.odom
                if pose is None or self.person_stop_active or self.side_aborted:
                    return self.terminate_trial('invalid_state')
                status = self.straight.step(pose, self.odom_ns, now)
                remaining = max(0.,finish.DIST-self.straight.progress)
                reason, ttl, _ = self.finish_sensors(now, remaining)
                if reason:
                    return self.terminate_trial(reason)
                if self.finish_route=='PASS_CLEAR' and intrusion(self.footprint_points(),base.ROBOT_LENGTH/2):
                    return self.terminate_trial('pass_corridor_occupied')
                limit = self.pose_limit(pose)
                if limit:
                    return self.terminate_trial(ODOM_STOPS[limit])
                if status!='RUN':
                    return self.terminate_trial(status)
                if now+ttl<=time.monotonic():
                    return self.terminate_trial('expired')
                if LIVE:
                    self.channel.send(PACKET.pack(now,now+ttl,finish.SPEED,0.,False))
                self.get_logger().info(f'[V424 STRAIGHT] forward={self.straight.progress:.4f} m',
                                       throttle_duration_sec=.15)

        def pose_limit(self, pose):
            if not self.start_pose or pose is None:
                return None
            x,y,h = self.start_pose
            dist = math.hypot(pose[0]-x,pose[1]-y)
            yaw = base.normalize_angle(pose[2]-h)
            limit = (b'ODOM_DIST' if dist >= DIST_LIMIT else
                     b'ODOM_YAW' if abs(yaw) >= ODOM_YAW_LIMIT else None)
            now = time.monotonic()
            if limit or self.pose_trace_at is None or now-self.pose_trace_at >= .25:
                self.pose_trace_at = now
                self.get_logger().info(
                    f'[V424 POSE] odom_yaw_delta_deg={math.degrees(yaw):+.2f} '
                    f'odom_displacement_m={dist:.4f} stamp_ns={self.odom_ns}')
            return limit

        def stop_for_pose(self, limit, now):
            self.side_aborted = True
            self.terminal = ODOM_STOPS[limit]
            self.channel.send(PACKET.pack(now,now,0.,0.,False))
            self.channel.send(limit)

        def checked_odom(self, msg):
            pos=msg.pose.pose.position
            q=msg.pose.pose.orientation
            if (msg.header.frame_id!='odom' or msg.child_frame_id!='base_footprint' or
                    not math.isfinite(pos.x) or not math.isfinite(pos.y) or
                    not .95<=sum(t*t for t in (q.w,q.x,q.y,q.z))<=1.05):
                self.odom=None
                self.odom_ns=0
                return
            super().odom_callback(msg)
            if self.odom is not None:
                self.odom_ns=msg.header.stamp.sec*10**9+msg.header.stamp.nanosec

        def remaining(self):
            scan=self.scan_data
            if (not super().sensors_ready() or scan is None or
                    scan.header.frame_id!='rplidar_link' or self.vision is None or
                    not all(math.isfinite(x) for x in (scan.angle_min,scan.angle_increment,scan.range_min,scan.range_max))
                    or not 0<=scan.range_min<scan.range_max):
                return 0.
            now_ns=self.get_clock().now().nanoseconds
            stamps=[self.odom_ns,scan.header.stamp.sec*10**9+scan.header.stamp.nanosec,self.vision[1]]
            ages=[(now_ns-stamp)*1e-9 for stamp in stamps]
            if ages[0]<-.03 or min(ages[1:])<0:
                return 0.
            return .3-max(ages)

        def sensors_ready(self):
            return self.remaining()>0

        def process_fusion(self,detections):
            if self.terminal:
                return
            if self.straight is not None:
                return self.final_tick()
            if not self.sensors_ready():
                self.prediction_hold('odom_scan_vision_stamp_or_frame')
                self.hold_dynamic('sensor age or frame')
                return
            if LIVE and not self.armed and self.late_enabled:
                return self.sensor_arm_tick()
            if self.empty_tick(detections):
                return
            if LIVE and not self.armed:
                ready = self.dynamic_ready(detections) and self.can_start()
                try:
                    if self.channel.recv(16)==b'GO':
                        if not ready:
                            raise RuntimeError('Target changed during arming. Restart trial.')
                        self.armed=True
                        self.arm_path_ns=self.fresh_gate.last
                        self.start_pose=self.odom[:3]
                        self.fresh_gate.reset()
                        self.get_logger().info('[V424 GO] waiting for two fresh predictions')
                        ready=False
                except BlockingIOError:
                    pass
                self.send_final(0.,0.,ready)
                return
            if LOST_FINISH and self.lost_finish_tick():
                return
            self.checked_gate = False
            super().process_fusion(detections)
            if not self.checked_gate:
                self.change_gate.reset()
                self.dwell.reset()

        def track_lost(self, now):
            """12-22: qualify의 추적 확인과 같은 기준으로 지금 추적이 없는가."""
            health = self.health_snapshot
            data = self.dynamic_data
            return (self.recovery_hold or not health or not health[0]['valid'] or not 0 <= now-health[1] <= .3
                    or any(k not in data or not data[k][0].data for k in ('track','valid')))

        def lost_finish_tick(self):
            """12-22: 완료 문 각도를 넘은 뒤 추적을 잃었으면 라이다만 보고 10 cm 직진으로 넘어간다. 처리했으면 True."""
            with self.sensor_lock:
                now = time.monotonic()
                passed = self.angle_passed_at
                if (passed is None or now-passed > LOST_FINISH_WINDOW_S or not self.started
                        or not self.side_active or self.side_aborted or self.person_stop_active
                        or self.odom is None or not self.track_lost(now)):
                    self.lost_dwell.reset()
                    return False
                reason, ttl, scan_ns = self.finish_sensors(now, finish.DIST)
                if reason:
                    self.lost_dwell.reset()
                    self.get_logger().info(f'[V424 LOST FINISH WAIT] {reason} since_angle={now-passed:.2f}s',
                                           throttle_duration_sec=.3)
                    return False
                self.reason = 'confirming_final_lost'
                self.publish_cmd(0., 0.)
                if self.lost_dwell.first is None:
                    self.get_logger().info(f'[V424 LOST FINISH] track lost {now-passed:.2f}s after angle gate; '
                                           f'lidar-only confirm')
                if self.lost_dwell.update(now, scan_ns, scan_ns):
                    self.finish_route = 'SIDE_LOST'
                    self.straight = finish.Straight(self.odom[:3], self.odom_ns, now)
                    self.avoid_state = 'FINAL_FORWARD'
                    self.get_logger().info(f'[V424 FINAL_FORWARD] route=SIDE_LOST target={finish.DIST:.3f} m')
                return True

        def can_start(self):
            hs=self.health_snapshot
            if (self.person_count!=1 or self.dynamic_path is None or self.odom is None or
                    not hs or not hs[0]['valid'] or hs[0].get('mode')!='FUSION_TRACK'):
                return False
            p=self.dynamic_path[0][0]
            x,y,h=self.odom[:3]
            dx,dy=p[0]-x,p[1]-y
            distance=math.hypot(dx,dy)
            self.start_distance=distance
            return (.18<=distance<=START_MAX_M and dx*math.cos(h)+dy*math.sin(h)>START_COS*distance
                    and self.sensors_ready() and self.footprint_points() is not None)

        def control_obstacle(self,angle,distance):
            if self.reference_yaw is None and self.odom is not None:
                self.reference_yaw=self.odom[2]
            if not self.person_seen or not self.armed:
                return self.publish_cmd(0.,0.)
            self.checked_gate = True
            if self.qualify(distance):
                return
            return super().control_obstacle(angle,distance)

        def send_final(self,v,w,ready=False):
            # Called after the inherited static, dynamic, TTC and person checks.
            now=time.monotonic()
            ttl=LEASE
            if self.armed and self.person_stop_active:
                self.dwell.reset()
                self.side_aborted=True
                self.reason='person_stop_latched'
            if ready or v or w:
                hs=self.health_snapshot
                path=self.dynamic_path
                if hs is None or not hs[0]['valid'] or path is None:
                    ttl=0.
                else:
                    now_ns=self.get_clock().now().nanoseconds
                    obs_age=(now_ns-hs[0]['stamp_ns'])*1e-9
                    ttl=min(ttl,self.remaining(),.3-path[1]-(now-path[2]),
                            .3-obs_age,.3-(now-hs[1]))
                    if obs_age<0:
                        ttl=0.
                if ttl<=0 or self.side_done or self.side_aborted or self.person_stop_active:
                    v=w=0.
                    ready=False
                    self.reason='stale_or_stopped'
            if v or w:
                if (not self.armed or not self.person_seen or not self.started and not self.can_start()):
                    v=w=0.
                    self.reason='await_confirmed_start'
                else:
                    self.started=True
            pose=self.odom
            limit = self.pose_limit(pose)
            if limit:
                return self.stop_for_pose(limit, now)
            phase = int(ready)
            if (self.armed and self.person_seen and not self.first_lock and not self.started
                    and not self.side_active and not self.side_aborted and not self.person_stop_active
                    and self.sensors_ready()):
                if self.acquire_since is None:
                    self.acquire_since = now
                if self.acquire_trace is None or now-self.acquire_trace>=.4:
                    self.acquire_trace = now
                    self.get_logger().info(f'[V424 INITIAL WAIT] elapsed={now-self.acquire_since:.2f}/5.00 reason={self.reason}')
                v=w=0.
                phase = ACQUIRE
            elif self.acquire_since is not None and not self.first_lock:
                # A sensor fault or a stop latch must never renew a 5-second window.
                self.channel.send(PACKET.pack(now,now,0.,0.,False))
                self.channel.send(b'ABORT')
                return
            self.channel.send(PACKET.pack(now,now+max(0.,ttl),v,w,phase))
            if self.side_active and w:
                self.last_turn = direction(w)
            if now-self.trace_at>=.4:
                self.trace_at=now
                mode='WAIT' if not self.armed else self.avoid_state
                if not self.armed and ready:
                    self.get_logger().info(f'[V424 TARGET] base_distance={self.start_distance:.3f}m mode=FUSION_TRACK')
                pose_text='none' if not pose else ','.join(f'{x:.3f}' for x in pose[:3])
                self.get_logger().info(f'[V424 DECISION] {mode} v={v:.3f} w={w:.3f} reason={self.reason} ttl={ttl:.3f} odom={pose_text}')

    def main():
        base.main(RecoveryPlanner)

    return SimpleNamespace(**locals())


# ── 단일 파일 진입점 ────────────────────────────────────────
def self_test():
    """Offline checks. No ROS, sockets, camera or motor output."""
    def check(condition, label):
        if not condition:
            raise RuntimeError('Self-test failed: ' + label)

    mask = BoltMask()
    for sign in (-1, 1):
        for angle in (130.,150.,170.):
            for distance in (.04,.065,.09):
                check(mask.is_bolt(sign*angle, distance), 'bolt boundary')
        for angle, distance in ((129.9,.06),(170.1,.06),(150.,.039),(150.,.091)):
            check(not mask.is_bolt(sign*angle, distance), 'keep outside window')
    msg = SimpleNamespace(angle_min=0., angle_increment=math.pi/6,
                          range_min=.05, range_max=40.,
                          ranges=[.06,.06,.06,.06,.06,.06,.06,.06,.06,.06,.06,.06])
    ranges, points, count = mask.apply(msg)
    check(count == 2 and len(points)==10, 'filter count')
    check([i for i,r in enumerate(ranges) if math.isnan(r)] == [1,11], 'scan coordinates')
    check(ranges[6]==.06 and msg.ranges==[.06]*12, 'front and original scan')
    msg.ranges[1], msg.ranges[11] = .04, math.inf
    ranges,_,count = mask.apply(msg)
    check(count == 0 and ranges[1] == .04 and ranges[11] == math.inf, 'invalid readings')

    g = _guard424()
    guard = g.Guard()
    check(guard.step(0.)==(0.,0.), 'unarmed')
    guard.receive(g.PACKET.pack(0.,.12,0.,0.,g.READY),0.)
    guard.arm(0.)
    guard.step(.10)
    try:
        guard.step(.19)
    except g.StopTrial as exc:
        check('heartbeat' in str(exc),'command watchdog')
    else:
        raise RuntimeError('Self-test failed: missing command heartbeat')

    finish = _finish424()
    segment = finish.Straight((0.,0.,0.),0,0.)
    for i in range(21):
        status = segment.step((i*.005,0.,0.),i*100_000_000,i*.1)
        check(status==('DONE' if i==20 else 'RUN'), 'odometry target')
    check(finish.DIST == .1 and finish.SPEED == .05, '10cm settings')
    check(finish.clearance([(.14,0.)],.12,.11,.01,.10)=='swept_body', 'swept body')
    check(_crossing424().intrusion([(.18,.04)],.06), 'corridor occupied')
    print('[V424 SELFTEST] PASS | bolt mask, command watchdog, 10cm finish, corridor checks | no ROS or motion')
    return 0


def ros_args():
    """12-21 사본: V424_ROS_ARGS("--ros-args -r /tf:=/pode1/tf ...")를 rclpy.init에 넘긴다."""
    return os.environ.get('V424_ROS_ARGS', '').split()


def cli():
    parser = argparse.ArgumentParser(description='Pinky V4.24 10cm | /scan -> 내장 필터 -> /scan_filtered | 기본 모터 OFF')
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--self-test', action='store_true', help='모터와 ROS 없이 필터 및 종료 조건 점검')
    group.add_argument('--worker', choices=ROLES, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.self_test:
        return self_test()
    if not args.worker:
        return main()
    # This option belongs to the parent process, not to the ROS argument parser.
    sys.argv[:] = [sys.argv[0], *ros_args()]
    if os.getenv('AMR_SCAN_TOPIC', SCAN_TOPIC) != SCAN_TOPIC:
        raise SystemExit('Expected AMR_SCAN_TOPIC=/scan_filtered')
    os.environ['AMR_SCAN_TOPIC'] = SCAN_TOPIC
    workers = {
        'lidar_filter': _lidar_filter,
        'perception': _perception_v415,
        'coordinate_transform': _coordinate_transform,
        'kalman_tracker': _kalman_tracker,
        'trajectory_predictor': _trajectory_predictor_v416,
        'collision_predictor': _collision_predictor,
        'planner': _planner_v424,
    }
    return workers[args.worker]().main()


if __name__ == '__main__':
    sys.exit(cli())
