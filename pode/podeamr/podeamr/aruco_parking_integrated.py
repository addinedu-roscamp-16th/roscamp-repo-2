
import math
import threading
import queue
import cv2
import numpy as np
from std_msgs.msg import Int32
import time

import rclpy

from rclpy.node import Node
from rclpy.signals import SignalHandlerOptions

from geometry_msgs.msg import PoseStamped, Twist
from nav_msgs.msg import Odometry


# Camera settings (same raw orientation as calibration)
#CAMERA_MATRIX_PATH = "/home/ane/pinky_pro/aruco_calibration/camera_params.npz"
import os
from ament_index_python.packages import get_package_share_directory

CAMERA_MATRIX_PATH = os.path.join(
    get_package_share_directory("podeamr"),
    "calibration",
    "camera_params.npz"
)

MARKER_IDS = (1, 2, 3)
MARKER_LENGTH = 0.05
CAMERA_PORT = 4002
SHOW_VIDEO = True
GST_PIPELINE = (
    f'udpsrc port={CAMERA_PORT} '
    'caps="application/x-rtp,media=video,encoding-name=H264,payload=96" ! '
    'rtph264depay ! h264parse ! avdec_h264 ! videoconvert ! '
    'video/x-raw,format=BGR,width=640,height=480 ! '
    'appsink max-buffers=1 drop=true sync=false'
)


def rotation_to_quaternion(r):
    trace = np.trace(r)
    if trace > 0:
        s = np.sqrt(trace + 1.0) * 2
        qw, qx, qy, qz = .25*s, (r[2,1]-r[1,2])/s, (r[0,2]-r[2,0])/s, (r[1,0]-r[0,1])/s
    elif r[0,0] > r[1,1] and r[0,0] > r[2,2]:
        s = np.sqrt(1+r[0,0]-r[1,1]-r[2,2])*2
        qw, qx, qy, qz = (r[2,1]-r[1,2])/s, .25*s, (r[0,1]+r[1,0])/s, (r[0,2]+r[2,0])/s
    elif r[1,1] > r[2,2]:
        s = np.sqrt(1+r[1,1]-r[0,0]-r[2,2])*2
        qw, qx, qy, qz = (r[0,2]-r[2,0])/s, (r[0,1]+r[1,0])/s, .25*s, (r[1,2]+r[2,1])/s
    else:
        s = np.sqrt(1+r[2,2]-r[0,0]-r[1,1])*2
        qw, qx, qy, qz = (r[1,0]-r[0,1])/s, (r[0,2]+r[2,0])/s, (r[1,2]+r[2,1])/s, .25*s
    return tuple(map(float, (qx,qy,qz,qw)))


class CameraWorker(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        self.stop_event = threading.Event()
        self.results = queue.Queue(maxsize=1)
        self.error = None
        self.selected_id = None

    def run(self):
        cap = None
        try:
            with np.load(CAMERA_MATRIX_PATH) as data:
                matrix = data['camera_matrix']
                dist = data['dist_coeffs']
            dictionary = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
            parameters = cv2.aruco.DetectorParameters_create()
            half = MARKER_LENGTH / 2
            obj = np.array([[-half,half,0],[half,half,0],[half,-half,0],[-half,-half,0]], dtype=np.float32)
            cap = cv2.VideoCapture(GST_PIPELINE, cv2.CAP_GSTREAMER)
            if not cap.isOpened():
                raise RuntimeError("Camera stream open failed")
            while not self.stop_event.is_set():
                ret, frame = cap.read()
                captured = time.monotonic()
                if not ret:
                    self.stop_event.wait(0.03)
                    continue
                gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
                corners, ids, _ = cv2.aruco.detectMarkers(gray, dictionary, parameters=parameters)
                pose = None
                labels = []
                if ids is not None:
                    cv2.aruco.drawDetectedMarkers(frame, corners, ids)
                    for i, marker_id in enumerate(ids.flatten()):
                        if marker_id not in MARKER_IDS or (self.selected_id is not None and marker_id != self.selected_id):
                            continue
                        success, rvec, tvec = cv2.solvePnP(obj, corners[i].reshape(4,2), matrix, dist, flags=cv2.SOLVEPNP_IPPE_SQUARE)
                        if not success:
                            continue
                        x,y,z = map(float, tvec.ravel())
                        rotation, _ = cv2.Rodrigues(rvec)
                        normal = rotation[:,2]
                        if not np.isfinite([x,y,z,*rotation.ravel()]).all() or z <= 0 or normal[2] >= 0:
                            continue
                        pose = (int(marker_id),x,y,z,*rotation_to_quaternion(rotation))
                        heading = np.degrees(np.arctan2(normal[0], -normal[2]))
                        bearing = np.degrees(np.arctan2(-x,z))
                        labels = [f'ID: {marker_id}', f'Forward: {z:.3f}m', f'Lateral: {-x:+.3f}m', f'Heading: {heading:+.1f}deg', f'Bearing: {bearing:+.1f}deg']
                        cv2.drawFrameAxes(frame, matrix, dist, rvec, tvec, half)
                        break
                display = cv2.rotate(frame, cv2.ROTATE_180)
                for i, label in enumerate(labels):
                    cv2.putText(display, label, (20,35+30*i), cv2.FONT_HERSHEY_SIMPLEX, .65, (0,255,0), 2)
                # 최신 프레임만 전달하여 처리 지연 누적 방지
                try:
                    self.results.get_nowait()
                except queue.Empty:
                    pass
                self.results.put_nowait((captured, display, pose))
        except Exception as exc:
            self.error = f'Camera worker failed: {exc}'
        finally:
            if cap is not None:
                cap.release()


class ID1Controller:
    def __init__(self, parent):
        self.parent = parent
        self.cmd_pub = parent.cmd_pub
        self.camera = parent.camera
        self.TARGET_FORWARD = 0.10
        self.WALL_GAP = 0.06 
        self.ODOM_TIMEOUT = 0.5
        self.ROTATE_TOL = math.radians(1.0)
        self.MOVE_TOL = 0.002
        self.phase = "APPROACH"
        self.odom = None
        self.odom_stamp = 0.0
        self.phase_start = 0.0
        self.settle = None
        self.FORWARD_TOL = 0.005
        self.LATERAL_TOL = 0.005
        self.MAX_LINEAR = 0.03
        self.MAX_ANGULAR = 0.15
        self.MARKER_TIMEOUT = 0.3
        self.SEARCH_SPEED = 0.10
        self.SEARCH_FIRST_TIME = 3.0
        self.SEARCH_REVERSE_TIME = 6.0
        self.FRAME_TIMEOUT = 0.3
        self.last_direction = 1.0
        self.seen_marker = False
        self.last_forward = None
        self.search_start = None
        self.search_failed = False
        self.pose = None
        self.stamp = 0.0
        self.stable_since = None
        self.done = False

    def get_logger(self):
        return self.parent.get_logger()

    def stop_robot(self):
        self.cmd_pub.publish(Twist())

    @staticmethod
    def wrap(a):
        return math.atan2(math.sin(a), math.cos(a))

    def abort(self, reason):
        self.done = True
        self.parent.change_state("ABORTED")
        self.stop_robot()
        self.get_logger().warn(reason)

    def enter(self, phase, now):
        self.phase = phase
        self.phase_start = now
        self.settle = None
        self.stop_robot()
        self.get_logger().info(phase)

    def begin_side(self, now):
        if self.odom is None or now-self.odom_stamp > self.ODOM_TIMEOUT:
            self.abort('ODOM UNAVAILABLE | STOP')
            return
        _,x,_,f,qx,qy,qz,qw = self.pose
        h = math.atan2(2*(qx*qz+qw*qy), -(1-2*(qx*qx+qy*qy)))
        self.saved_forward = f
        self.saved_heading = h
        self.wall_move = f*math.cos(h)-self.WALL_GAP
        self.side_move = abs(f*math.sin(h)) + 0.03
        if self.wall_move < 0:
            self.abort('WALL DISTANCE TOO SMALL | NO REVERSE')
            return
        # Positive heading means clockwise alignment; marker then lies left.
        self.side_sign = 1.0 if h >= 0 else -1.0
        self.wall_yaw = self.wrap(self.odom[2]-h)
        self.side_yaw = self.wrap(self.wall_yaw+self.side_sign*math.pi/2)
        self.get_logger().info(f'F={f:.3f} H={math.degrees(h):+.2f} WALL MOVE={self.wall_move:.3f} SIDE MOVE={self.side_move:.3f}')
        self.enter('ALIGN_WALL', now)

    def side_control(self, now):
        if self.odom is None or now-self.odom_stamp > self.ODOM_TIMEOUT:
            self.abort('ODOM UNAVAILABLE | STOP')
            return
        if now-self.phase_start > 40:
            self.abort('SIDE PARKING TIMEOUT | STOP')
            return
        x,y,yaw = self.odom
        cmd = Twist()
        if self.phase in ('ALIGN_WALL','TURN_SIDE'):
            target = self.wall_yaw if self.phase == 'ALIGN_WALL' else self.side_yaw
            error = self.wrap(target-yaw)
            if abs(error) <= self.ROTATE_TOL:
                if self.settle is None:
                    self.settle = now
                if now-self.settle >= 0.3:
                    self.move_start = (x,y)
                    self.enter('MOVE_WALL' if self.phase == 'ALIGN_WALL' else 'MOVE_SIDE',now)
                    return
            else:
                self.settle = None
                cmd.angular.z = math.copysign(min(0.15,max(0.04,abs(error)*0.8)),error)
        elif self.phase in ('MOVE_WALL','MOVE_SIDE'):
            wall = self.phase == 'MOVE_WALL'
            target = self.wall_yaw if wall else self.side_yaw
            distance = self.wall_move if wall else self.side_move
            dx,dy = x-self.move_start[0],y-self.move_start[1]
            remaining = distance-dx*math.cos(target)-dy*math.sin(target)
            error = self.wrap(target-yaw)
            if abs(error)>math.radians(10):
                self.abort('MOVE HEADING ERROR | STOP')
                return
            if remaining <= self.MOVE_TOL:
                if wall:
                    self.enter('TURN_SIDE',now)
                else:
                    self.done = True
                    self.stop_robot()
                    self.get_logger().info('SIDE PARKING COMPLETE')
                return
            cmd.linear.x = min(0.03,max(0.008,remaining*0.7))
            cmd.angular.z = max(-0.10,min(0.10,error))
        self.cmd_pub.publish(cmd)

    def control(self):
        now = time.monotonic()
        if self.done:
            self.stop_robot()
            return
        if self.phase != 'APPROACH':
            self.side_control(now)
            return
        if now - self.stamp > self.FRAME_TIMEOUT:
            self.stable_since = None
            self.stop_robot()
            # Never search blindly if the video stream itself is stale.
            if self.search_start is not None:
                self.search_failed = True
            return
        if self.pose is None:
            self.stable_since = None
            if not self.seen_marker or self.search_failed or self.last_forward is None or self.last_forward <= self.TARGET_FORWARD + self.FORWARD_TOL:
                self.stop_robot()
                return
            if self.search_start is None:
                self.search_start = now
                self.stop_robot()
                return
            elapsed = now - self.search_start
            cmd = Twist()
            if elapsed < self.SEARCH_FIRST_TIME:
                cmd.angular.z = self.last_direction * self.SEARCH_SPEED
            elif elapsed < self.SEARCH_FIRST_TIME + self.SEARCH_REVERSE_TIME:
                cmd.angular.z = -self.last_direction * self.SEARCH_SPEED
            else:
                self.search_failed = True
                self.get_logger().warn('SEARCH TIMEOUT | STOP')
            self.cmd_pub.publish(cmd)
            return
        if self.search_start is not None:
            self.get_logger().info('ID 1 REACQUIRED | RESUME')
        self.search_start = None
        self.search_failed = False
        self.seen_marker = True
        marker_id, x, y, z, *_ = self.pose
        if self.camera.selected_id is None:
            self.camera.selected_id = marker_id
        if marker_id != self.camera.selected_id:
            self.stop_robot()
            return
        self.last_forward = z
        lateral = -x
        error = z - self.TARGET_FORWARD
        bearing = math.atan2(lateral, z)
        if abs(bearing) > math.radians(1):
            self.last_direction = -1.0 if bearing > 0 else 1.0
        cmd = Twist()
        if abs(error) <= self.FORWARD_TOL and abs(lateral) <= self.LATERAL_TOL:
            if self.stable_since is None:
                self.stable_since = now
            if now - self.stable_since >= 0.5:
                self.begin_side(now)
                return
        else:
            self.stable_since = None
            if abs(lateral) > self.LATERAL_TOL:
                cmd.angular.z = max(-self.MAX_ANGULAR, min(self.MAX_ANGULAR, -1.0 * bearing))
            if abs(bearing) < math.radians(12) and error > self.FORWARD_TOL:
                cmd.linear.x = min(self.MAX_LINEAR, 0.7 * error)
            elif error < -self.FORWARD_TOL:
                # No automatic reverse: rear clearance is not verified.
                cmd = Twist()
                self.get_logger().warn('TOO CLOSE | reposition manually', throttle_duration_sec=1.0)
        self.cmd_pub.publish(cmd)
        self.get_logger().info(f'ID {marker_id} | Forward: {z:.3f} | Lateral: {lateral:+.3f} | V: {cmd.linear.x:.3f} | W: {cmd.angular.z:+.3f}', throttle_duration_sec=0.5)

class ArucoParking(Node):

    def __init__(self):
        super().__init__("aruco_parking")

        # =========================
        # ROS 통신
        # =========================

        # 내부 검출 결과만 제어에 사용. 토픽은 모니터링용으로 유지.
        self.pose_pub = self.create_publisher(PoseStamped, "/aruco/marker_pose", 10)
        self.id_pub = self.create_publisher(Int32, "/aruco/marker_id", 10)

        self.odom_sub = self.create_subscription(
            Odometry,
            "/odom",
            self.odom_callback,
            10
        )

        self.cmd_pub = self.create_publisher(
            Twist,
            "/cmd_vel",
            10
        )

        # =========================
        # 제어 파라미터
        # =========================

        self.KP_HEADING = 0.7
        self.KP_ROTATE = 1.2

        self.MAX_ANGULAR = 0.25
        self.MIN_ANGULAR = 0.05

        self.HEADING_TOLERANCE = 3.0
        self.LATERAL_TOLERANCE = 0.005

        self.ROTATE_ANGLE = 90.0
        self.ROTATE_TOLERANCE = 1.0

        self.ALIGN_TIME = 0.5
        self.ROTATE_SETTLE_TIME = 0.3

        self.MARKER_TIMEOUT = 0.3
        self.ODOM_TIMEOUT = 0.5
        self.ROTATE_TIMEOUT = 30.0

        self.EMA_ALPHA = 0.3

        # Lateral 이동 파라미터
        self.LINEAR_SPEED = 0.03
        self.MIN_LINEAR = 0.01

        self.KP_LINEAR = 1.0
        self.KP_MOVE_HEADING = 1.0

        self.MOVE_TOLERANCE = 0.003
        self.MOVE_TIMEOUT = 30.0
        self.MOVE_OFFSET = 0.007

        # 최종 Heading 정렬
        self.FINAL_HEADING_TOLERANCE = 3.0
        self.FINAL_ALIGN_TIME = 0.5
        self.FINAL_ALIGN_TIMEOUT = 15.0

        self.final_align_start_time = None

        # =========================
        # ArUco 상태 변수
        # =========================

        self.heading = None
        self.filtered_heading = None

        self.lateral = None
        self.filtered_lateral = None

        self.last_marker_time = None
        self.align_start_time = None

        # Forward 거리 조정
        self.TARGET_FORWARD = 0.15
        self.ID3_APPROACH_FORWARD = 0.10
        self.ID3_TARGET_FORWARD = 0.18
        self.ID3_SIDE_SKIP_TOLERANCE = 0.005
        self.FORWARD_TOLERANCE = 0.005
        self.FORWARD_ALIGN_TIME = 0.5
        self.FORWARD_TIMEOUT = 30.0

        self.forward = None
        self.filtered_forward = None
        self.forward_start_time = None

        # 180도 회전
        self.FINAL_ROTATE_ANGLE = 180.0
        self.FINAL_ROTATE_OFFSET = 0
        self.FINAL_ROTATE_TOLERANCE = 1.0

        # 후진 주차
        self.REVERSE_DISTANCE = 0.08
        self.REVERSE_SPEED = 0.03
        self.REVERSE_TIMEOUT = 40.0

        self.REVERSE_ENABLED = True

        self.reverse_start_x = None
        self.reverse_start_y = None
        self.reverse_start_yaw = None
        self.reverse_start_time = None

        # =========================
        # Odom 상태 변수
        # =========================

        self.current_yaw = None
        self.last_odom_time = None

        self.rotate_start_yaw = None
        self.target_yaw = None

        self.rotate_start_time = None
        self.rotate_settle_start = None

        self.saved_lateral = None

        # 현재 Odom 위치
        self.current_x = None
        self.current_y = None

        # Lateral 이동 정보
        self.move_start_x = None
        self.move_start_y = None
        self.move_start_yaw = None

        self.move_target_distance = None
        self.move_start_time = None

        # =========================
        # 상태 머신
        # =========================

        self.state = "WAIT_MARKER"
        self.active_marker_id = None
        self.initial_search_start = None
        self.INITIAL_SEARCH_SPEED = 0.10
        self.INITIAL_SEARCH_FIRST_TIME = 10.0
        self.INITIAL_SEARCH_TOTAL_TIME = 30.0
        self.last_frame_time = None
        self.search_start = None
        self.search_sign = 1.0
        self.seen_marker = False
        self.SEARCH_SPEED = 0.10
        self.SEARCH_FIRST_TIME = 3.0
        self.SEARCH_TOTAL_TIME = 9.0
        self.APPROACH_TIMEOUT = 60.0
        self.approach_start = None
        self.side_distance = 0.0
        self.wall_yaw = None

        self.timer = self.create_timer(
            0.05,
            self.control_loop
        )

        self.camera = CameraWorker()
        self.camera_timer = self.create_timer(0.03, self.process_camera_result)
        self.id1 = ID1Controller(self)
        self.camera.start()
        self.get_logger().info("Integrated ArUco parking started")

    def process_camera_result(self):
        # ROS 콜백과 GUI는 메인 스레드에서 실행한다.
        if self.camera.error is not None:
            self.change_state("ABORTED")
            self.stop_robot()
            self.get_logger().error(self.camera.error, throttle_duration_sec=2.0)
            return
        try:
            captured, frame, pose = self.camera.results.get_nowait()
        except queue.Empty:
            return
        self.last_frame_time = captured
        self.id1.stamp = captured
        self.id1.pose = pose if pose is not None and pose[0] == 1 else None
        if pose is not None and time.monotonic() - captured <= self.MARKER_TIMEOUT:
            marker_id, x, y, z, qx, qy, qz, qw = pose
            if self.active_marker_id is None:
                self.active_marker_id = marker_id
                self.camera.selected_id = marker_id
            if marker_id != self.active_marker_id:
                return
            msg = PoseStamped()
            msg.header.stamp = self.get_clock().now().to_msg()
            msg.header.frame_id = "camera_optical_frame"
            msg.pose.position.x, msg.pose.position.y, msg.pose.position.z = x, y, z
            msg.pose.orientation.x, msg.pose.orientation.y = qx, qy
            msg.pose.orientation.z, msg.pose.orientation.w = qz, qw
            self.pose_callback(msg)
            # 처리 지연으로 오래된 측정값이 새 값처럼 취급되지 않도록 한다.
            if self.last_marker_time is not None:
                self.last_marker_time = captured
            self.pose_pub.publish(msg)
            self.id_pub.publish(Int32(data=marker_id))
        if SHOW_VIDEO:
            cv2.putText(frame, self.id1.phase if self.active_marker_id == 1 and self.state not in ("HOLDING", "ABORTED") else self.state, (20, 185), cv2.FONT_HERSHEY_SIMPLEX,
                        0.6, (0, 255, 255), 2)
            cv2.imshow("ArUco Parking", frame)
            if cv2.waitKey(1) & 0xff == ord('q'):
                self.change_state("ABORTED")
                self.stop_robot()

    # =========================
    # 각도 정규화
    # =========================

    def normalize_angle(self, angle):

        return math.atan2(
            math.sin(angle),
            math.cos(angle)
        )

    # =========================
    # EMA 필터
    # =========================

    def ema_filter(self, previous, current):

        if previous is None:
            return current

        return (
            self.EMA_ALPHA * current
            + (1.0 - self.EMA_ALPHA) * previous
        )

    # =========================
    # ArUco Pose 수신
    # =========================

    def pose_callback(self, msg):

        x = msg.pose.position.x
        z = msg.pose.position.z

        qx = msg.pose.orientation.x
        qy = msg.pose.orientation.y
        qz = msg.pose.orientation.z
        qw = msg.pose.orientation.w

        values = [x, z, qx, qy, qz, qw]

        if (
            not all(math.isfinite(v) for v in values)
            or z <= 0
        ):
            self.last_marker_time = None
            return

        norm = math.sqrt(
            qx*qx + qy*qy + qz*qz + qw*qw
        )

        if norm < 1e-6:
            self.last_marker_time = None
            return

        qx /= norm
        qy /= norm
        qz /= norm
        qw /= norm

        normal_x = 2.0 * (
            qx*qz + qw*qy
        )

        normal_z = 1.0 - 2.0 * (
            qx*qx + qy*qy
        )

        if normal_z >= 0:
            self.last_marker_time = None
            return

        self.heading = math.degrees(
            math.atan2(normal_x, -normal_z)
        )

        # 기존 카메라 좌표계 기준
        # 오른쪽 양수, 왼쪽 음수

        self.lateral = -x

        self.forward = z

        now = time.monotonic()

        if (
            self.last_marker_time is None
            or now - self.last_marker_time
            > self.MARKER_TIMEOUT
        ):
            self.filtered_heading = None
            self.filtered_lateral = None

        self.filtered_heading = self.ema_filter(
            self.filtered_heading,
            self.heading
        )

        self.filtered_lateral = self.ema_filter(
            self.filtered_lateral,
            self.lateral
        )


        if (
            self.last_marker_time is None
            or now - self.last_marker_time
            > self.MARKER_TIMEOUT
        ):
            self.filtered_forward = None

        self.filtered_forward = self.ema_filter(
            self.filtered_forward,
            self.forward
        )

        self.last_marker_time = now

    # =========================
    # Odom 수신
    # =========================

    def odom_callback(self, msg):

        q = msg.pose.pose.orientation

        values = [q.x, q.y, q.z, q.w]

        if not all(math.isfinite(v) for v in values):
            self.last_odom_time = None
            return

        norm = math.sqrt(sum(v*v for v in values))

        if norm < 1e-6:
            self.last_odom_time = None
            return

        x, y, z, w = [v / norm for v in values]

        siny = 2.0 * (
            w*z + x*y
        )

        cosy = 1.0 - 2.0 * (
            y*y + z*z
        )

        self.current_yaw = math.atan2(
            siny,
            cosy
        )

   

        px = msg.pose.pose.position.x
        py = msg.pose.pose.position.y

        if not all(math.isfinite(v) for v in [px, py]):
            self.last_odom_time = None
            return

        self.current_x = px
        self.current_y = py

        self.last_odom_time = time.monotonic()

    # =========================
    # 회전 속도 계산
    # =========================

    def calculate_angular(self, error, kp):

        angular = kp * error

        angular = max(
            -self.MAX_ANGULAR,
            min(self.MAX_ANGULAR, angular)
        )

        if 0 < abs(angular) < self.MIN_ANGULAR:

            angular = math.copysign(
                self.MIN_ANGULAR,
                angular
            )

        return angular

    # =========================
    # 상태 변경
    # =========================

    def change_state(self, new_state):

        if self.state != new_state:

            self.get_logger().info(
                f"{self.state} -> {new_state}"
            )

            self.state = new_state

    # =========================
    # 메인 제어 루프
    # =========================

    def begin_final_approach(self):
        self.change_state("FINAL_HEADING_ALIGN")

    def control_loop(self):

        cmd = Twist()
        now = time.monotonic()

        # 이번 테스트에서는 전진 금지
        cmd.linear.x = 0.0

        # =========================
        # 정지 상태
        # =========================

        if self.state in ("HOLDING", "ABORTED"):

            self.get_logger().info(
                f"STOP STATE: {self.state} | "
                f"ID: {self.active_marker_id} | "
                f"Forward: {self.forward} | "
                f"Target: {self.ID3_TARGET_FORWARD} | "
                f"Heading: {self.heading}",
                throttle_duration_sec=1.0
            )

            self.cmd_pub.publish(cmd)
            return

        if self.active_marker_id is not None and self.initial_search_start is not None:
            self.initial_search_start = None
            self.get_logger().info(f"INITIAL SEARCH COMPLETE | ID {self.active_marker_id}")
            self.cmd_pub.publish(cmd)
            return

        if self.active_marker_id == 1:
            self.id1.odom = (self.current_x, self.current_y, self.current_yaw) if self.last_odom_time is not None else None
            self.id1.odom_stamp = self.last_odom_time or 0.0
            self.id1.control()
            if self.id1.done and self.state != "ABORTED":
                self.change_state("HOLDING")
            return

        # =========================
        # Odom 유효성 확인
        # =========================

        if (
            self.last_odom_time is None
            or now - self.last_odom_time
            > self.ODOM_TIMEOUT
        ):

            if self.initial_search_start is not None or self.state in (
                "APPROACH",
                "ROTATE_90",
                "MOVE_LATERAL",
                "RETURN_ROTATE",
                "FINAL_HEADING_ALIGN",
                "ADJUST_FORWARD",
                "ROTATE_180",
                "REVERSE_PARKING",
            ):
                self.change_state("ABORTED")
            else:
                self.change_state("WAIT_MARKER")
                self.align_start_time = None

            self.cmd_pub.publish(cmd)

            self.get_logger().warning(
                "ODOM UNAVAILABLE | STOP",
                throttle_duration_sec=1.0
            )

            return

        # Initial search before any marker ID has been selected.
        if self.active_marker_id is None:
            if self.last_frame_time is None or now - self.last_frame_time > self.MARKER_TIMEOUT:
                if self.initial_search_start is not None:
                    self.change_state("ABORTED")
                    self.get_logger().warning("INITIAL SEARCH: CAMERA LOST | STOP")
                self.cmd_pub.publish(cmd)
                return
            if self.initial_search_start is None:
                self.initial_search_start = now
                self.get_logger().info("INITIAL SEARCH | ID 3, ID 1 OR ID 2")
            elapsed = now - self.initial_search_start
            if elapsed >= self.INITIAL_SEARCH_TOTAL_TIME:
                self.change_state("ABORTED")
                self.get_logger().warning("INITIAL SEARCH TIMEOUT | STOP")
            else:
                cmd.angular.z = self.INITIAL_SEARCH_SPEED * (-1.0 if elapsed < self.INITIAL_SEARCH_FIRST_TIME else 1.0)
            self.cmd_pub.publish(cmd)
            return


        # Initial visual approach and bounded reacquisition.
        if self.active_marker_id in (3, 2) and self.state in ("WAIT_MARKER", "APPROACH"):
            approach_forward = (self.ID3_APPROACH_FORWARD if self.active_marker_id == 3
                                else self.TARGET_FORWARD)
            fresh = (self.last_marker_time is not None and
                     now - self.last_marker_time <= self.MARKER_TIMEOUT)
            if self.approach_start is not None and now - self.approach_start > self.APPROACH_TIMEOUT:
                self.change_state("ABORTED")
            elif not fresh:
                self.get_logger().warning(
                    "APPROACH | MARKER LOST",
                    throttle_duration_sec=0.5
                )
                self.align_start_time = None
                if self.seen_marker:
                    if self.search_start is None:
                        self.search_start = now
                    elapsed = now - self.search_start
                    if elapsed >= self.SEARCH_TOTAL_TIME:
                        self.change_state("ABORTED")
                    elif (self.last_frame_time is not None and
                          now - self.last_frame_time <= self.MARKER_TIMEOUT and
                          self.forward > approach_forward + self.FORWARD_TOLERANCE):
                        cmd.angular.z = self.SEARCH_SPEED * self.search_sign * (1 if elapsed < self.SEARCH_FIRST_TIME else -1)
            else:
                self.seen_marker = True
                self.search_start = None
                if self.approach_start is None:
                    self.approach_start = now
                self.change_state("APPROACH")
                f, l = self.filtered_forward, self.filtered_lateral
                self.get_logger().info(
                    f"APPROACH DEBUG | "
                    f"ID={self.active_marker_id} | "
                    f"F={f:.3f} | "
                    f"L={l:+.3f} | "
                    f"H={self.filtered_heading:+.2f} | "
                    f"Raw F={self.forward:.3f} | "
                    f"Raw L={self.lateral:+.3f}",
                    throttle_duration_sec=0.5
                )
                bearing = math.atan2(l, f)
                if abs(l) > 0.001:
                    self.search_sign = -math.copysign(1.0, l)
                if f < approach_forward - self.FORWARD_TOLERANCE or self.forward < approach_forward - self.FORWARD_TOLERANCE:
                    self.change_state("ABORTED")
                    self.get_logger().warning("TOO CLOSE | STOP")
                elif (abs(f-approach_forward) <= self.FORWARD_TOLERANCE and
                      abs(l) <= self.LATERAL_TOLERANCE and
                      abs(self.forward-approach_forward) <= self.FORWARD_TOLERANCE and
                      abs(self.lateral) <= self.LATERAL_TOLERANCE):
                    if self.align_start_time is None:
                        self.align_start_time = now
                    elif now-self.align_start_time >= self.ALIGN_TIME:
                        h = math.radians(self.filtered_heading)
                        # Right-positive camera convention; ROS yaw is left-positive.
                        self.wall_yaw = self.normalize_angle(self.current_yaw-h)
                        if self.active_marker_id == 3:
                            side = l * math.cos(h) - f * math.sin(h)
                            self.side_distance = abs(side)
                            side_skip_tol = self.ID3_SIDE_SKIP_TOLERANCE
                            self.get_logger().info(
                                f"ID 3 SIDE PLAN | L={l:+.3f} | Signed Side={side:+.3f}"
                            )
                        else:
                            side = -f*math.sin(h)
                            self.side_distance = abs(side) + 0.01
                            side_skip_tol = self.MOVE_TOLERANCE
                        self.rotate_start_yaw = self.current_yaw
                        self.target_yaw = self.normalize_angle(self.wall_yaw-math.copysign(math.pi/2, side if abs(side)>1e-6 else 1.0))
                        self.rotate_start_time = now
                        self.rotate_settle_start = None
                        self.get_logger().info(f"APPROACH COMPLETE | F={f:.3f} | H={math.degrees(h):+.2f} | Side={self.side_distance:.3f}")
                        if self.side_distance <= side_skip_tol:
                            if self.active_marker_id == 3:
                                self.get_logger().info("ID 3 | SIDE MOVE SKIPPED")
                            self.final_align_start_time = now
                            self.align_start_time = None
                            self.change_state("FINAL_HEADING_ALIGN")
                        else:
                            self.change_state("ROTATE_90")
                else:
                    self.align_start_time = None
                    if abs(l) > self.LATERAL_TOLERANCE or abs(self.lateral) > self.LATERAL_TOLERANCE:
                        cmd.angular.z = max(-0.15, min(0.15, -1.5*bearing))
                    if abs(bearing) < math.radians(12) and f > approach_forward+self.FORWARD_TOLERANCE and self.forward > approach_forward+self.FORWARD_TOLERANCE:
                        cmd.linear.x = min(self.LINEAR_SPEED, max(0.005, f-approach_forward))
            self.cmd_pub.publish(cmd)
            return

        # =========================
        # ArUco 유효성 확인
        # =========================

        # 90도 회전 중에는 마커가
        # 보이지 않아도 Odom으로 제어

        if self.state not in (
            "ROTATE_90",
            "MOVE_LATERAL",
            "RETURN_ROTATE",
            "FINAL_HEADING_ALIGN",
            "ADJUST_FORWARD",
            "ROTATE_180",
            "REVERSE_PARKING",
        ):

            if (
                self.last_marker_time is None
                or now - self.last_marker_time
                > self.MARKER_TIMEOUT
            ):

                self.change_state("WAIT_MARKER")

                self.align_start_time = None
                self.filtered_heading = None
                self.filtered_lateral = None

                self.cmd_pub.publish(cmd)

                self.get_logger().info(
                    "MARKER UNAVAILABLE | STOP",
                    throttle_duration_sec=1.0
                )

                return

        # =========================
        # 1. 마커 대기
        # =========================

        if self.state == "WAIT_MARKER":

            self.change_state("HEADING_ALIGN")

        # =========================
        # 2. Heading 정렬
        # =========================

        if self.state == "HEADING_ALIGN":

            error = self.filtered_heading

            if abs(error) <= self.HEADING_TOLERANCE:

                cmd.angular.z = 0.0

                if abs(self.heading) <= self.HEADING_TOLERANCE:

                    if self.align_start_time is None:

                        self.align_start_time = now

                    elif (
                        now - self.align_start_time
                        >= self.ALIGN_TIME
                    ):

                        self.change_state(
                            "CHECK_LATERAL"
                        )

                else:
                    self.align_start_time = None

            else:

                self.align_start_time = None

                cmd.angular.z = self.calculate_angular(
                    -math.radians(error),
                    self.KP_HEADING
                )

        # =========================
        # 3. Lateral 방향 확인
        # =========================

        elif self.state == "CHECK_LATERAL":

            if (
                abs(self.filtered_heading)
                > self.HEADING_TOLERANCE
                or abs(self.heading)
                > self.HEADING_TOLERANCE
            ):

                self.align_start_time = None
                self.change_state("HEADING_ALIGN")

                self.cmd_pub.publish(cmd)
                return

            self.saved_lateral = (
                self.filtered_lateral
            )

            self.rotate_start_yaw = (
                self.current_yaw
            )

            if (
                self.saved_lateral
                > self.LATERAL_TOLERANCE
            ):

                # 오른쪽: 시계방향 90도
                self.target_yaw = self.normalize_angle(
                    self.rotate_start_yaw
                    - math.radians(self.ROTATE_ANGLE)
                )

                self.get_logger().info(
                    "LATERAL POSITIVE -> RIGHT 90 DEG"
                )

            elif (
                self.saved_lateral
                < -self.LATERAL_TOLERANCE
            ):

                # 왼쪽: 반시계방향 90도
                self.target_yaw = self.normalize_angle(
                    self.rotate_start_yaw
                    + math.radians(self.ROTATE_ANGLE)
                )

                self.get_logger().info(
                    "LATERAL NEGATIVE -> LEFT 90 DEG"
                )

            else:

                self.final_align_start_time = now
                self.align_start_time = None

                self.begin_final_approach()

                self.get_logger().info(
                    "LATERAL ALREADY CENTERED"
                )

                self.cmd_pub.publish(cmd)
                return

            self.rotate_start_time = now
            self.rotate_settle_start = None

            self.change_state("ROTATE_90")

        # =========================
        # 4. Odom 기반 90도 회전
        # =========================

        elif self.state == "ROTATE_90":

            if (
                now - self.rotate_start_time
                > self.ROTATE_TIMEOUT
            ):

                self.change_state("ABORTED")

                self.get_logger().warning(
                    "ROTATION TIMEOUT | STOP"
                )

                self.cmd_pub.publish(cmd)
                return

            yaw_error = self.normalize_angle(
                self.target_yaw - self.current_yaw
            )

            rotated_angle = self.normalize_angle(
                self.current_yaw
                - self.rotate_start_yaw
            )

            if (
                abs(math.degrees(yaw_error))
                <= self.ROTATE_TOLERANCE
            ):

                cmd.angular.z = 0.0

                if self.rotate_settle_start is None:

                    self.rotate_settle_start = now

                elif (
                    now - self.rotate_settle_start
                    >= self.ROTATE_SETTLE_TIME
                ):

                    # Lateral 이동 시작 위치 저장
                    self.move_start_x = self.current_x
                    self.move_start_y = self.current_y

                    # 90도 회전 목표 방향 유지
                    self.move_start_yaw = self.target_yaw

                    # 이동할 거리 저장
                    self.move_target_distance = abs(
                        self.side_distance
                    ) 

                    self.move_start_time = now

                    self.change_state("MOVE_LATERAL")

                    self.get_logger().info(
                        f"90 DEG ROTATION COMPLETE | "
                        f"Move Target: "
                        f"{self.move_target_distance:.3f} m"
                    )

            else:

                self.rotate_settle_start = None

                cmd.angular.z = self.calculate_angular(
                    yaw_error,
                    self.KP_ROTATE
                )

            self.get_logger().info(
                f"State: {self.state} | "
                f"Rotated: "
                f"{math.degrees(rotated_angle):+.2f} deg | "
                f"Remaining: "
                f"{math.degrees(yaw_error):+.2f} deg | "
                f"W: {cmd.angular.z:+.3f}",
                throttle_duration_sec=0.5
            )


        # =========================
        # 5. Lateral 거리만큼 전진
        # =========================

        elif self.state == "MOVE_LATERAL":

            # 이동 시간 초과 시 정지
            if (
                now - self.move_start_time
                > self.MOVE_TIMEOUT
            ):

                self.change_state("ABORTED")

                self.get_logger().warning(
                    "MOVE TIMEOUT | STOP"
                )

                self.cmd_pub.publish(cmd)
                return

            # 이동 시작점 기준 위치 변화량
            dx = self.current_x - self.move_start_x
            dy = self.current_y - self.move_start_y

            # 목표 방향으로 실제 이동한 거리
            moved_distance = (
                math.cos(self.move_start_yaw) * dx
                + math.sin(self.move_start_yaw) * dy
            )

            # 남은 이동 거리
            remaining_distance = (
                self.move_target_distance
                - moved_distance
            )

            # 이동 중 방향 오차
            yaw_error = self.normalize_angle(
                self.move_start_yaw
                - self.current_yaw
            )

            # 방향이 크게 틀어지면 정지
            if abs(math.degrees(yaw_error)) > 10.0:

                self.change_state("ABORTED")

                self.get_logger().warning(
                    "MOVE HEADING ERROR | STOP"
                )

                self.cmd_pub.publish(cmd)
                return

            # 목표 거리 도달
            if remaining_distance <= self.MOVE_TOLERANCE:

                cmd.linear.x = 0.0
                cmd.angular.z = 0.0

                # 처음 Heading 정렬을 마쳤던 방향으로 복귀
                self.target_yaw = self.wall_yaw

                # 회전 시간 초기화
                self.rotate_start_time = now
                self.rotate_settle_start = None

                self.change_state("RETURN_ROTATE")

                self.get_logger().info(
                    f"LATERAL MOVE COMPLETE | "
                    f"Target: "
                    f"{self.move_target_distance:.3f} m | "
                    f"Moved: {moved_distance:.3f} m"
                )

            else:

                # 목표 지점에 가까워질수록 감속
                cmd.linear.x = min(
                    self.LINEAR_SPEED,
                    max(
                        self.MIN_LINEAR,
                        self.KP_LINEAR * remaining_distance
                    )
                )

                # 직진 중 Odom 방향 유지
                cmd.angular.z = max(
                    -0.15,
                    min(
                        0.15,
                        self.KP_MOVE_HEADING * yaw_error
                    )
                )

            self.get_logger().info(
                f"State: {self.state} | "
                f"Target: "
                f"{self.move_target_distance:.3f} m | "
                f"Moved: {moved_distance:.3f} m | "
                f"Remaining: {remaining_distance:.3f} m | "
                f"Yaw Error: "
                f"{math.degrees(yaw_error):+.2f} deg | "
                f"V: {cmd.linear.x:.3f} | "
                f"W: {cmd.angular.z:+.3f}",
                throttle_duration_sec=0.5
            )

        # =========================
        # 6. 마커 방향으로 복귀 회전
        # =========================

        elif self.state == "RETURN_ROTATE":

            # 회전 시간 초과 시 정지
            if (
                now - self.rotate_start_time
                > self.ROTATE_TIMEOUT
            ):

                self.change_state("ABORTED")

                self.get_logger().warning(
                    "RETURN ROTATION TIMEOUT | STOP"
                )

                self.cmd_pub.publish(cmd)
                return

            # 제자리 회전
            cmd.linear.x = 0.0

            # 목표 방향과 현재 방향의 오차
            yaw_error = self.normalize_angle(
                self.target_yaw - self.current_yaw
            )

            # 목표 각도 도달
            if (
                abs(math.degrees(yaw_error))
                <= self.ROTATE_TOLERANCE
            ):

                cmd.angular.z = 0.0

                if self.rotate_settle_start is None:

                    self.rotate_settle_start = now

                elif (
                    now - self.rotate_settle_start
                    >= self.ROTATE_SETTLE_TIME
                ):

                    # 기존 Heading 필터 초기화
                    self.filtered_heading = None
                    self.filtered_lateral = None
                    self.last_marker_time = None

                    self.align_start_time = None
                    self.final_align_start_time = now

                    self.begin_final_approach()

                    self.get_logger().info(
                        "RETURN ROTATION COMPLETE "
                        "-> FINAL HEADING ALIGN"
                    )

            else:

                self.rotate_settle_start = None

                cmd.angular.z = self.calculate_angular(
                    yaw_error,
                    self.KP_ROTATE
                )

            self.get_logger().info(
                f"State: {self.state} | "
                f"Target Yaw: "
                f"{math.degrees(self.target_yaw):+.2f} deg | "
                f"Current Yaw: "
                f"{math.degrees(self.current_yaw):+.2f} deg | "
                f"Remaining: "
                f"{math.degrees(yaw_error):+.2f} deg | "
                f"V: {cmd.linear.x:.3f} | "
                f"W: {cmd.angular.z:+.3f}",
                throttle_duration_sec=0.5
            )


        # =========================
        # 7. 최종 Heading 정렬
        # =========================

        elif self.state == "FINAL_HEADING_ALIGN":

            heading_tol = self.FINAL_HEADING_TOLERANCE
            # 전진 금지
            cmd.linear.x = 0.0

            # 최종 정렬 시간 제한
            if (
                now - self.final_align_start_time
                > self.FINAL_ALIGN_TIMEOUT
            ):

                self.change_state("ABORTED")

                self.get_logger().warning(
                    "FINAL ALIGN TIMEOUT | STOP"
                )

                self.cmd_pub.publish(cmd)
                return

            # 마커 재인식 대기
            if (
                self.last_marker_time is None
                or now - self.last_marker_time
                > self.MARKER_TIMEOUT
                or self.filtered_heading is None
            ):

                self.align_start_time = None
                self.filtered_heading = None

                self.cmd_pub.publish(cmd)

                self.get_logger().info(
                    "WAITING FOR MARKER REACQUISITION",
                    throttle_duration_sec=1.0
                )

                return

            error = self.filtered_heading

            # Heading 허용 오차 이내
            if (
                abs(error)
                <= heading_tol
            ):

                cmd.angular.z = 0.0

                if (
                    abs(self.heading)
                    <= heading_tol
                ):

                    if self.align_start_time is None:

                        self.align_start_time = now

                    elif (
                        now - self.align_start_time
                        >= self.FINAL_ALIGN_TIME
                    ):

                        self.forward_start_time = now
                        self.align_start_time = None

                        self.change_state("ADJUST_FORWARD")

                        self.get_logger().info(
                            "FINAL HEADING ALIGN COMPLETE "
                            "-> ADJUST FORWARD"
                        )

                else:

                    self.align_start_time = None

            # Heading 보정 회전
            else:

                self.align_start_time = None

                cmd.angular.z = self.calculate_angular(
                    -math.radians(error),
                    self.KP_HEADING
                )

            self.get_logger().info(
                f"State: {self.state} | "
                f"Heading: {self.heading:+.2f} deg | "
                f"Filtered: {error:+.2f} deg | "
                f"Lateral: "
                f"{self.filtered_lateral:+.3f} m | "
                f"V: {cmd.linear.x:.3f} | "
                f"W: {cmd.angular.z:+.3f}",
                throttle_duration_sec=0.5
            )


        # =========================
        # 8. Forward 거리 조정
        # =========================

        elif self.state == "ADJUST_FORWARD":

            if (
                now - self.forward_start_time
                > self.FORWARD_TIMEOUT
            ):
                self.change_state("ABORTED")
                self.get_logger().warning(
                    "FORWARD TIMEOUT | STOP"
                )
                self.cmd_pub.publish(cmd)
                return

            # 마커 유실 시 정지
            if (
                self.last_marker_time is None
                or now - self.last_marker_time
                > self.MARKER_TIMEOUT
                or self.filtered_forward is None
                or self.filtered_heading is None
            ):
                self.align_start_time = None
                self.cmd_pub.publish(cmd)
                return

            target_forward = (self.ID3_TARGET_FORWARD if self.active_marker_id == 3
                              else self.TARGET_FORWARD)
            heading_tol = self.FINAL_HEADING_TOLERANCE
            # Forward 거리 오차
            distance_error = (
                self.filtered_forward
                - target_forward
            )

            heading_error = self.filtered_heading

            # Heading이 틀어지면 회전부터 보정
            if (
                abs(heading_error)
                > heading_tol
            ):
                self.align_start_time = None

                cmd.linear.x = 0.0

                cmd.angular.z = self.calculate_angular(
                    -math.radians(heading_error),
                    self.KP_HEADING
                )

            # 목표 거리 도달
            elif (
                abs(distance_error)
                <= self.FORWARD_TOLERANCE
            ):
                cmd.linear.x = 0.0
                cmd.angular.z = 0.0

                raw_distance_error = (
                    self.forward - target_forward
                )

                if (
                    abs(raw_distance_error)
                    > self.FORWARD_TOLERANCE
                    or abs(self.heading)
                    > heading_tol
                ):
                    self.align_start_time = None

                elif self.align_start_time is None:
                    self.align_start_time = now

                elif (
                    now - self.align_start_time
                    >= self.FORWARD_ALIGN_TIME
                ):
                    if self.active_marker_id == 3:
                        self.change_state("HOLDING")
                        self.cmd_pub.publish(cmd)
                        self.get_logger().info(
                            f"ID 3 | FRONT PARKING COMPLETE | "
                            f"F={self.filtered_forward:.3f} | "
                            f"L={self.filtered_lateral:+.3f} | "
                            f"H={self.filtered_heading:+.2f}"
                        )
                        return

                    # ID 2: 기존 180도 회전 시작 방향 저장
                    self.rotate_start_yaw = self.current_yaw

                    self.target_yaw = self.normalize_angle(
                        self.rotate_start_yaw
                        + math.radians(
                            self.FINAL_ROTATE_ANGLE
                            + self.FINAL_ROTATE_OFFSET
                        )
                    )

                    self.rotate_start_time = now
                    self.rotate_settle_start = None

                    self.change_state("ROTATE_180")

                    self.get_logger().info(
                        "FORWARD ADJUST COMPLETE "
                        "-> ROTATE 180"
                    )

            else:
                self.align_start_time = None

                # 양수: 전진
                # 음수: 후진
                speed = min(
                    self.LINEAR_SPEED,
                    max(
                        self.MIN_LINEAR,
                        abs(distance_error)
                        * self.KP_LINEAR
                    )
                )

                cmd.linear.x = math.copysign(
                    speed,
                    distance_error
                )

                cmd.angular.z = 0.0

            self.get_logger().info(
                f"State: {self.state} | "
                f"Forward: "
                f"{self.filtered_forward:.3f} m | "
                f"Error: {distance_error:+.3f} m | "
                f"Heading: {heading_error:+.2f} deg | "
                f"V: {cmd.linear.x:+.3f}",
                throttle_duration_sec=0.5
            )

        # =========================
        # 9. Odom 기반 180도 회전
        # =========================

        elif self.state == "ROTATE_180":

            if (
                now - self.rotate_start_time
                > self.ROTATE_TIMEOUT
            ):
                self.change_state("ABORTED")
                self.get_logger().warning(
                    "180 ROTATION TIMEOUT | STOP"
                )
                self.cmd_pub.publish(cmd)
                return

            yaw_error = self.normalize_angle(
                self.target_yaw - self.current_yaw
            )

            cmd.linear.x = 0.0

            if (
                abs(math.degrees(yaw_error))
                <= self.FINAL_ROTATE_TOLERANCE
            ):
                cmd.angular.z = 0.0

                if self.rotate_settle_start is None:
                    self.rotate_settle_start = now

                elif (
                    now - self.rotate_settle_start
                    >= self.ROTATE_SETTLE_TIME
                ):
                    self.reverse_start_x = self.current_x
                    self.reverse_start_y = self.current_y

                    self.reverse_start_yaw = self.target_yaw
                    self.reverse_start_time = now

                    if self.REVERSE_ENABLED:

                        self.change_state(
                            "REVERSE_PARKING"
                        )

                    else:

                        self.change_state("HOLDING")

                        self.get_logger().warning(
                            "REVERSE DISABLED | STOP"
                        )

                    self.get_logger().info(
                        "180 DEG ROTATION COMPLETE"
                    )

            else:
                self.rotate_settle_start = None

                # 180도 부근에서 회전 방향이
                # 갑자기 반전되는 현상 방지
                if yaw_error < -math.pi / 2:
                    yaw_error += 2.0 * math.pi

                cmd.angular.z = self.calculate_angular(
                    yaw_error,
                    self.KP_ROTATE
                )

            self.get_logger().info(
                f"State: {self.state} | "
                f"Remaining: "
                f"{math.degrees(yaw_error):+.2f} deg | "
                f"W: {cmd.angular.z:+.3f}",
                throttle_duration_sec=0.5
            )

        # =========================
        # 10. Odom 기반 0.05m 후진
        # =========================

        elif self.state == "REVERSE_PARKING":

            if (
                not self.REVERSE_ENABLED
                or now - self.reverse_start_time
                > self.REVERSE_TIMEOUT
            ):
                self.change_state("ABORTED")
                self.get_logger().warning(
                    "REVERSE ABORTED | STOP"
                )
                self.cmd_pub.publish(cmd)
                return

            dx = self.current_x - self.reverse_start_x
            dy = self.current_y - self.reverse_start_y

            # 후진 방향으로 이동한 거리
            moved_distance = -(
                math.cos(self.reverse_start_yaw) * dx
                + math.sin(self.reverse_start_yaw) * dy
            )

            remaining_distance = (
                self.REVERSE_DISTANCE
                - moved_distance
            )

            yaw_error = self.normalize_angle(
                self.reverse_start_yaw
                - self.current_yaw
            )

            # 방향 오차가 너무 크면 정지
            if abs(math.degrees(yaw_error)) > 10.0:

                self.change_state("ABORTED")

                self.get_logger().warning(
                    "REVERSE HEADING ERROR | STOP"
                )

                self.cmd_pub.publish(cmd)
                return

            # 목표 거리 도달
            if (
                remaining_distance
                <= self.MOVE_TOLERANCE
            ):
                cmd.linear.x = 0.0
                cmd.angular.z = 0.0

                self.change_state("HOLDING")

                self.get_logger().info(
                    f"PARKING COMPLETE | "
                    f"Reversed: {moved_distance:.3f} m"
                )

            else:

                # 후진 및 목표 지점 감속
                cmd.linear.x = -min(
                    self.REVERSE_SPEED,
                    max(
                        self.MIN_LINEAR,
                        self.KP_LINEAR
                        * remaining_distance
                    )
                )

                # 후진 중 방향 유지
                cmd.angular.z = max(
                    -0.15,
                    min(
                        0.15,
                        self.KP_MOVE_HEADING * yaw_error
                    )
                )

            self.get_logger().info(
                f"State: {self.state} | "
                f"Target: {self.REVERSE_DISTANCE:.3f} m | "
                f"Moved: {moved_distance:.3f} m | "
                f"Remaining: {remaining_distance:.3f} m | "
                f"V: {cmd.linear.x:+.3f} | "
                f"W: {cmd.angular.z:+.3f}",
                throttle_duration_sec=0.5
            )

        # =========================
        # 속도 명령 발행
        # =========================

        self.cmd_pub.publish(cmd)

        if self.state == "HEADING_ALIGN":

            self.get_logger().info(
                f"State: {self.state} | "
                f"Heading: {self.heading:+.2f} deg | "
                f"Filtered: "
                f"{self.filtered_heading:+.2f} deg | "
                f"Lateral: "
                f"{self.filtered_lateral:+.3f} m | "
                f"W: {cmd.angular.z:+.3f}",
                throttle_duration_sec=0.5
            )

    # =========================
    # 로봇 정지
    # =========================

    def stop_robot(self):

        self.cmd_pub.publish(Twist())


def main(args=None):

    rclpy.init(
        args=args,
        signal_handler_options=SignalHandlerOptions.NO
    )

    node = ArucoParking()

    try:

        rclpy.spin(node)

    except KeyboardInterrupt:

        pass

    finally:

        if rclpy.ok():

            for _ in range(3):

                node.stop_robot()
                time.sleep(0.05)

        node.camera.stop_event.set()
        node.camera.join(timeout=1.0)
        if SHOW_VIDEO:
            cv2.destroyAllWindows()
        node.destroy_node()

        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
