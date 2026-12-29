"""도킹 S4: dock_server 노드 시험 (ROS, 한 프로세스, 실물 없음).

격리: 도메인 TEST_DOMAIN(87) + ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST.
실물 로봇(도메인 4 · 6, 다른 PC)에 이동 명령이 갈 수 없다.

- 가짜 센서(정지 odom, 마커 ID 2를 0.15 m에 둔 합성 영상, camera_info)로 dry_run 목표를 본다:
  수락 · feedback · 결과, 중복 거절, 취소, 센서 끊김, 오래된 · 같은 영상, 시간 초과, 예외,
  종료 때 정지.
- 닫힌 고리 가짜 로봇(sim_pode.SimPode)으로 dry_run=false 전체 경로를
  ID 3 · 2 · 1에서 끝까지 돌린다.
  가짜 로봇이다. 실물 주행 확인이 아니다.
"""
import math
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

rclpy = pytest.importorskip("rclpy")
pytest.importorskip("fleet_interfaces")

from action_msgs.msg import GoalStatus  # noqa: E402
from fleet_interfaces.action import Dock  # noqa: E402
from geometry_msgs.msg import Twist  # noqa: E402
from nav_msgs.msg import Odometry  # noqa: E402
from pode_dock import dock_server as ds  # noqa: E402
from pode_dock import fsm as F  # noqa: E402
from rclpy.action import ActionClient  # noqa: E402
from rclpy.context import Context  # noqa: E402
from rclpy.duration import Duration  # noqa: E402
from rclpy.executors import MultiThreadedExecutor  # noqa: E402
from rclpy.node import Node  # noqa: E402
from rclpy.parameter import Parameter  # noqa: E402
from rclpy.qos import qos_profile_sensor_data  # noqa: E402
from sensor_msgs.msg import CameraInfo, Image  # noqa: E402
from sim_pode import SimPode, facing_marker, image_msg, info_msg  # noqa: E402
from test_aruco import render  # noqa: E402

TEST_DOMAIN = 87
os.environ["ROS_AUTOMATIC_DISCOVERY_RANGE"] = "LOCALHOST"
CONTRACT = Path(__file__).resolve().parents[3] / "interfaces" / "fleet_interfaces" / "contract.yaml"
DRY = {"dry_run": True}
LONG_MEASURE = {"dry_run": True, "measure_frames": 1000, "measure_min_frames": 1000,
                "measure_timeout_s": 30.0}
IMAGE = render([(2, 0.0, 0.0, 0.15, 0.0)])     # ID 2, 정면 0.15 m (ID 2 목표 거리)


def wait(future, timeout=10.0):
    end = time.monotonic() + timeout
    while not future.done():
        assert time.monotonic() < end, "timed out waiting for a future"
        time.sleep(0.01)
    return future.result()


class Harness:
    """dock_server + 시험 노드(액션 클라이언트 2개, cmd_vel 기록, 가짜 센서)."""

    def __init__(self, overrides=None, sim=None, off=()):
        self.ctx = Context()
        rclpy.init(context=self.ctx, domain_id=TEST_DOMAIN)
        params = [Parameter("contract_file", value=str(CONTRACT))]
        params += [Parameter(k, value=v) for k, v in (overrides or {}).items()]
        self.server = ds.DockServer(context=self.ctx, namespace="pode1",
                                    parameter_overrides=params)
        self.tester = Node("tester", context=self.ctx, namespace="pode1")
        self.cmds = []                       # (monotonic, v, w)
        self.tester.create_subscription(Twist, "cmd_vel", self._on_cmd, 10)
        self.clients = [ActionClient(self.tester, Dock, "dock") for _ in range(2)]
        self.feedback = []
        self.executor = MultiThreadedExecutor(num_threads=8, context=self.ctx)
        self.executor.add_node(self.server)
        self.executor.add_node(self.tester)
        self.sim = None
        if sim is not None:
            self.sim = sim(self.ctx)
            self.executor.add_node(self.sim)
        self._spin = threading.Thread(target=self.executor.spin, daemon=True)
        self._spin.start()
        # 가짜 센서
        self.odom_on = self.image_on = self.info_on = sim is None
        for flag in off:                      # 처음부터 내지 않을 센서(가짜 센서가 돌기 전에)
            setattr(self, flag, False)
        self.image_delay = 0.0
        self.frozen_stamp = None
        self._stop = threading.Event()
        if sim is None:
            self._odom_pub = self.tester.create_publisher(Odometry, "odom",
                                                          qos_profile_sensor_data)
            self._image_pub = self.tester.create_publisher(Image, "camera/image_raw",
                                                           qos_profile_sensor_data)
            self._info_pub = self.tester.create_publisher(CameraInfo, "camera/camera_info",
                                                          qos_profile_sensor_data)
            self._feeder = threading.Thread(target=self._feed, daemon=True)
            self._feeder.start()
        for client in self.clients:
            assert client.wait_for_server(timeout_sec=5.0)
        time.sleep(0.5)   # 서버가 보인 직후 보낸 목표는 사라질 수 있다(ROS 2 탐색 시점)

    def _on_cmd(self, msg):
        self.cmds.append((time.monotonic(), msg.linear.x, msg.angular.z))

    def _feed(self):
        """odom 20 Hz(정지), 영상 · camera_info 15 Hz. stamp는 노드 시계(camera_rx와 같음)."""
        next_odom = next_image = time.monotonic()
        while not self._stop.is_set():
            t = time.monotonic()
            if t >= next_odom:
                next_odom += 0.05
                if self.odom_on:
                    msg = Odometry()
                    msg.header.stamp = self.tester.get_clock().now().to_msg()
                    msg.pose.pose.orientation.w = 1.0
                    self._odom_pub.publish(msg)
            if t >= next_image:
                next_image += 1.0 / 15
                now = self.tester.get_clock().now()
                stamp = (now - Duration(seconds=self.image_delay)).to_msg()
                if self.frozen_stamp is not None:
                    stamp = self.frozen_stamp
                if self.info_on:
                    self._info_pub.publish(info_msg(stamp))
                if self.image_on:
                    self._image_pub.publish(image_msg(IMAGE, stamp))
            time.sleep(0.005)

    def send(self, client=0, dock_id="WORK"):
        return self.clients[client].send_goal_async(
            Dock.Goal(dock_id=dock_id), feedback_callback=lambda m: self.feedback.append(
                m.feedback.phase))

    def run_goal(self, dock_id="WORK", timeout=10.0, during=None):
        """목표 하나를 끝까지: (상태, 결과, 수락 시각, 결과 시각)."""
        handle = wait(self.send(dock_id=dock_id))
        assert handle.accepted
        accepted = time.monotonic()
        if during is not None:
            during(handle)
        res = wait(handle.get_result_async(), timeout)
        return res.status, res.result, accepted, time.monotonic()

    def cmds_between(self, t0, t1=math.inf):
        return [(v, w) for t, v, w in self.cmds if t0 <= t <= t1]

    def close(self):
        # 가짜 센서 · spin 스레드가 끝난 뒤에 지운다. daemon 스레드가 rclpy 안에 있는 채로
        # 프로세스가 끝나면 종료 처리에서 abort(terminate called … / stderr 잠금)가 났다(SIGTERM 시험)
        self._stop.set()
        feeder = getattr(self, "_feeder", None)
        if feeder is not None:
            feeder.join(timeout=2.0)
        self.executor.shutdown(timeout_sec=2.0)
        self._spin.join(timeout=2.0)
        # rclpy destroy_node는 액션 클라이언트를 남긴다(fleet_manager 시험 conftest와 같은 문제)
        for client in self.clients:
            client.destroy()
        for node in (self.server, self.tester, self.sim):
            if node is not None:
                node.destroy_node()
        rclpy.shutdown(context=self.ctx)
        # shutdown만으로는 DDS 참가자가 남는다(Context가 지워질 때 끝남). 남으면 같은 PC의 다음 시험
        # 프로세스끼리 서로 찾지 못하는 일을 봤다(따로 띄운 서버로 간 목표 요청이 사라짐)
        self.ctx.destroy()


@pytest.fixture
def harness():
    made = []

    def make(overrides=None, sim=None, off=()):
        h = Harness(overrides, sim, off)
        made.append(h)
        return h

    yield make
    for h in made:
        h.close()


def assert_all_zero(cmds):
    assert cmds, "no cmd_vel at all"
    assert all(v == 0.0 and w == 0.0 for v, w in cmds), cmds


def assert_quiet_after(h, end, seconds=1.5):
    time.sleep(seconds)
    assert h.cmds_between(end + 0.2) == []


# ================= 종료 신호(SIGINT · SIGTERM) 때 정지: 먼저 돈다 =================
@pytest.mark.parametrize("sig", ["SIGINT", "SIGTERM"])
def test_process_signal_during_goal_sends_zero(sig):
    """main()을 따로 띄우고 목표 중 Ctrl+C(SIGINT) · SIGTERM → 0 속도를 내고 끝남(코드 0).

    클라이언트 쪽도 새 파이썬에서 돌린다(이 파일의 __main__). 같은 pytest 프로세스에서 앞 시험이
    만들고 지운 ROS 컨텍스트가 남아 있으면, 따로 띄운 서버로 가는 목표 요청이 사라지는 일을 봤다
    (서버 로그에 요청이 오지 않음). 새 파이썬에서도, 이 pytest 프로세스가 컨텍스트를 여러 번
    만들고 지운 뒤에는 생겼다(따로 띄운 ROS 프로세스 12개가 있을 때는 생기지 않음). 그래서 이 시험을
    프로세스 안 시험보다 먼저(파일 맨 앞) 둔다.
    """
    run = subprocess.run([sys.executable, __file__, "signal", sig], capture_output=True,
                         text=True, timeout=60)
    assert run.returncode == 0, run.stdout + run.stderr
    assert "SIGNAL_CHECK ok" in run.stdout, run.stdout + run.stderr


# ================= R11: 목표가 없으면 내지 않음 =================
def test_idle_sends_no_cmd_vel(harness):
    h = harness(DRY)
    time.sleep(1.5)
    assert h.cmds == []
    assert h.tester.count_publishers("/pode1/cmd_vel") == 1


# ================= 문서 S4 확인 1 · 2 =================
def test_dry_run_goal_measures_and_returns(harness, capfd):
    h = harness(DRY)
    time.sleep(0.5)
    status, result, accepted, ended = h.run_goal()
    assert status == GoalStatus.STATUS_SUCCEEDED and result.success
    assert h.feedback == ["MEASURE"]
    assert h.server.last_result.reason == "" and h.server.last_result.phase == "MEASURE"
    # 정면 0.15 m의 ID 2(목표 0.15 m): 앞 오차는 0 근처.
    # heading은 S3에서 본 정면 합성 영상의 PnP 흔들림(약 5.6°, ±10° 안)이
    # 그대로 나오고(고치지 않음),
    # 옆 오차는 그 heading으로 이상적 자세가 마커를 중심으로 돈 만큼(−15 cm · sin h)이다
    assert abs(result.error_x_cm) < 0.5
    assert abs(result.error_yaw_deg) < 10.0
    expected_y = -15.0 * math.sin(math.radians(result.error_yaw_deg))
    assert abs(result.error_y_cm - expected_y) < 0.3
    sent = h.cmds_between(accepted - 0.1)
    assert_all_zero(sent)
    assert len(sent) >= 3
    assert_quiet_after(h, ended)
    err = capfd.readouterr().err
    assert "DOCK phase=MEASURE robot=/pode1 dock_id=WORK" in err
    assert "DOCK_OK robot=/pode1 dock_id=WORK phase=MEASURE" in err


# ================= 진단 기록(처리기록 35.19, 환경 변수로만 켬) =================
def test_diag_records_timings_without_changing_result(harness, monkeypatch, tmp_path):
    base = str(tmp_path / "diag")
    monkeypatch.setenv(ds.DIAG_ENV, base)
    h = harness(DRY)
    time.sleep(0.5)
    status, result, _, _ = h.run_goal()
    assert status == GoalStatus.STATUS_SUCCEEDED and result.success
    frames = (tmp_path / "diag_frames.csv").read_text().splitlines()
    ticks = (tmp_path / "diag_ticks.csv").read_text().splitlines()
    goals = (tmp_path / "diag_goals.csv").read_text().splitlines()
    assert frames[0].startswith("stamp_ns,dds_source_ns,dds_received_ns,callback_enter_ns")
    assert len(frames) > 5 and len(ticks) > 5 and len(goals) == 2
    assert goals[1].split(",")[1:] == ["1", "", "MEASURE"]
    for line in frames[1:]:
        st, src, rcv, enter, a0, a1, fset, _ = (int(x) for x in line.split(","))
        # DDS 보냄 ≤ 받음 ≤ 콜백 ≤ 검출 시작 ≤ 끝
        assert 0 < src <= rcv <= enter <= a0 <= a1
        assert fset == 0 or fset >= a1                       # 갱신은 검출 뒤(옛 영상이면 0)
        assert st <= rcv                                     # stamp(발행 쪽 시각) ≤ 받음
    tick_t = [int(x.split(",")[0]) for x in ticks[1:]]
    assert all(b > a for a, b in zip(tick_t, tick_t[1:], strict=False))


def test_diag_off_by_default_writes_nothing(harness, monkeypatch, tmp_path):
    monkeypatch.delenv(ds.DIAG_ENV, raising=False)
    monkeypatch.chdir(tmp_path)
    h = harness(DRY)
    time.sleep(0.5)
    status, _, _, _ = h.run_goal()
    assert status == GoalStatus.STATUS_SUCCEEDED
    assert h.server._diag_file is None and len(h.server._diag_frames) == 0
    assert list(tmp_path.iterdir()) == []


# ================= 문서 S4 확인 4 · R1 =================
def test_simultaneous_goals_one_rejected(harness):
    h = harness(DRY)
    futures = [h.send(0), h.send(1)]
    handles = [wait(f) for f in futures]
    accepted = [g for g in handles if g.accepted]
    assert len(accepted) == 1 and len([g for g in handles if not g.accepted]) == 1
    res = wait(accepted[0].get_result_async())
    assert res.status == GoalStatus.STATUS_SUCCEEDED
    # 끝난 뒤에는 다시 받는다
    status, result, _, _ = h.run_goal()
    assert status == GoalStatus.STATUS_SUCCEEDED and result.success


# ================= 문서 S4 확인 3 · R10 =================
def test_cancel_right_after_accept(harness, capfd):
    h = harness(DRY)
    status, result, accepted, ended = h.run_goal(during=lambda g: wait(g.cancel_goal_async()))
    assert status == GoalStatus.STATUS_CANCELED and not result.success
    assert h.server.last_result.reason == "CANCELED"
    sent = h.cmds_between(accepted - 0.1)
    assert_all_zero(sent)
    assert len(sent) >= 3
    assert_quiet_after(h, ended)
    assert "DOCK_FAIL robot=/pode1 dock_id=WORK phase=MEASURE reason=CANCELED" in (
        capfd.readouterr().err)


# ================= R2: 시작할 때 센서가 없음 =================
@pytest.mark.parametrize("off, reason", [("odom_on", "ODOM_LOST"), ("image_on", "CAMERA_LOST"),
                                         ("info_on", "CAMERA_LOST")])
def test_missing_sensor_at_start(harness, off, reason):
    h = harness(DRY, off=(off,))
    status, result, accepted, ended = h.run_goal()
    assert status == GoalStatus.STATUS_ABORTED and not result.success
    assert h.server.last_result.reason == reason
    assert 0.9 <= ended - accepted <= 1.6          # R2: 1 s
    assert_all_zero(h.cmds_between(accepted - 0.1))
    assert_quiet_after(h, ended)


# ================= R13: 재는 중에 센서가 끊김 =================
@pytest.mark.parametrize("off, reason, limit", [("odom_on", "ODOM_LOST", 0.5),
                                                ("image_on", "CAMERA_LOST", 0.3)])
def test_sensor_lost_while_measuring(harness, off, reason, limit):
    h = harness(LONG_MEASURE)
    time.sleep(0.5)
    cut = {}

    def cut_later(_handle):
        time.sleep(1.0)
        setattr(h, off, False)
        cut["t"] = time.monotonic()

    status, result, accepted, ended = h.run_goal(during=cut_later)
    assert status == GoalStatus.STATUS_ABORTED and h.server.last_result.reason == reason
    assert ended - cut["t"] <= limit + 0.4         # 끊김 판정 + 0 속도 3번(0.1 s) + 전달
    assert_all_zero(h.cmds_between(accepted - 0.1))
    assert_quiet_after(h, ended)


# ================= 오래된 · 같은 영상을 쓰지 않음 =================
def test_stale_image_is_camera_lost(harness):
    h = harness(DRY)
    h.image_delay = 0.5                            # header.stamp가 0.5 s 전(0.3 s 넘음)
    time.sleep(0.5)
    status, _, accepted, ended = h.run_goal()
    assert status == GoalStatus.STATUS_ABORTED and h.server.last_result.reason == "CAMERA_LOST"
    assert 0.9 <= ended - accepted <= 1.6


def test_repeated_same_image_is_camera_lost(harness):
    h = harness(DRY)
    time.sleep(0.3)
    h.frozen_stamp = h.tester.get_clock().now().to_msg()   # 같은 영상(같은 stamp)만 계속 옴
    status, _, accepted, ended = h.run_goal()
    assert status == GoalStatus.STATUS_ABORTED and h.server.last_result.reason == "CAMERA_LOST"


# ================= R14 =================
def test_goal_timeout(harness):
    h = harness({**LONG_MEASURE, "goal_timeout_s": 0.8})
    status, _, accepted, ended = h.run_goal()
    assert status == GoalStatus.STATUS_ABORTED and h.server.last_result.reason == "TIMEOUT"
    assert 0.8 <= ended - accepted <= 1.3
    assert_all_zero(h.cmds_between(accepted - 0.1))


# ================= 예외 · 종료 때 정지 =================
def test_exception_in_control_loop_stops(harness, monkeypatch, capfd):
    h = harness(LONG_MEASURE)
    calls = {"n": 0}
    real_step = F.DockFsm.step

    def broken(self, *args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 10:
            raise ValueError("boom")
        return real_step(self, *args, **kwargs)

    monkeypatch.setattr(F.DockFsm, "step", broken)
    status, result, accepted, ended = h.run_goal()
    assert status == GoalStatus.STATUS_ABORTED and not result.success
    assert h.server.last_result.reason == "EXCEPTION"
    sent = h.cmds_between(accepted - 0.1)
    assert_all_zero(sent)
    assert sent[-3:] == [(0.0, 0.0)] * 3
    assert_quiet_after(h, ended)
    assert "ValueError: boom" in capfd.readouterr().err
    # 점유가 풀려 다음 목표를 받는다
    monkeypatch.setattr(F.DockFsm, "step", real_step)
    handle = wait(h.send())
    assert handle.accepted
    wait(handle.cancel_goal_async())
    wait(handle.get_result_async())


def test_dry_run_motion_never_published(harness, monkeypatch):
    # FSM이 잘못해 0이 아닌 명령을 내도(가정) 노드는 내보내지 않고 0 속도 3번 뒤 끝낸다
    h = harness(DRY)

    def moving(self, now, odom, frame, cancel=False):
        return F.Step(F.Command(0.02, 0.1), "MEASURE", None)

    monkeypatch.setattr(F.DockFsm, "step", moving)
    status, _, accepted, ended = h.run_goal()
    assert status == GoalStatus.STATUS_ABORTED and h.server.last_result.reason == "EXCEPTION"
    assert_all_zero(h.cmds_between(accepted - 0.1))
    assert_quiet_after(h, ended)


def test_halt_during_goal_sends_zero(harness):
    h = harness(LONG_MEASURE)
    handle = wait(h.send())
    assert handle.accepted
    accepted = time.monotonic()
    time.sleep(0.6)
    halted = time.monotonic()
    h.server.halt()                                 # main()이 끄기 전에 부르는 것
    res = wait(handle.get_result_async())
    assert res.status == GoalStatus.STATUS_ABORTED and not res.result.success
    assert h.server.last_result.reason == "SHUTDOWN"
    assert_all_zero(h.cmds_between(accepted - 0.1))
    assert len(h.cmds_between(halted - 0.01)) >= 3
    assert_quiet_after(h, time.monotonic())
    # 꺼지는 중에는 새 목표를 받지 않는다
    assert not wait(h.send()).accepted


def signal_check(sig_name):
    """새 파이썬에서: 서버 프로세스를 띄우고 목표 중 신호를 보낸 뒤 cmd_vel을 본다."""
    sig = getattr(signal, sig_name)
    env = dict(os.environ, ROS_DOMAIN_ID=str(TEST_DOMAIN),
               ROS_AUTOMATIC_DISCOVERY_RANGE="LOCALHOST")
    args = [sys.executable, "-m", "pode_dock.dock_server", "--ros-args",
            "-r", "__ns:=/pode1", "-p", f"contract_file:={CONTRACT}"]
    for k, v in LONG_MEASURE.items():
        args += ["-p", f"{k}:={str(v).lower() if isinstance(v, bool) else v}"]
    h = _ClientOnly()       # 가짜 센서 · 클라이언트 · cmd_vel 기록만, 서버는 따로 띄운 프로세스
    proc = subprocess.Popen(args, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True)
    lines = []
    reader = threading.Thread(target=lambda: lines.extend(proc.stdout), daemon=True)
    reader.start()
    try:
        end = time.monotonic() + 15.0
        while not any("dock_server for pode1" in line for line in lines):
            assert proc.poll() is None and time.monotonic() < end, "".join(lines)
            time.sleep(0.05)
        assert h.client.wait_for_server(timeout_sec=10.0)
        time.sleep(1.0)   # 서버가 보인 직후 보낸 목표는 사라질 수 있다(ROS 2 탐색 시점)
        handle = wait(h.client.send_goal_async(Dock.Goal(dock_id="WORK")))
        assert handle.accepted
        accepted = time.monotonic()
        time.sleep(0.8)
        proc.send_signal(sig)
        signaled = time.monotonic()
        proc.wait(timeout=10)
        reader.join(timeout=2)
        out = "".join(lines)
        assert proc.returncode == 0, out
        time.sleep(0.3)
        assert_all_zero(h.cmds_between(accepted - 0.1))
        after = h.cmds_between(signaled)
        assert len(after) >= 3, out
        assert "shutting down during a goal: sending zero velocity" in out, out
        print(f"SIGNAL_CHECK ok {sig_name}: {len(after)} zero cmd_vel after the signal,"
              f" exit code {proc.returncode}", flush=True)
    finally:
        if proc.poll() is None:
            proc.kill()
        h.close()


class _ClientOnly(Harness):
    """서버 없이 시험 노드(가짜 센서 · 클라이언트 · cmd_vel 기록)만."""

    def __init__(self):
        self.ctx = Context()
        rclpy.init(context=self.ctx, domain_id=TEST_DOMAIN)
        self.server = None
        self.sim = None
        self.tester = Node("tester", context=self.ctx, namespace="pode1")
        self.cmds = []
        self.tester.create_subscription(Twist, "cmd_vel", self._on_cmd, 10)
        self.client = ActionClient(self.tester, Dock, "dock")
        self.clients = [self.client]
        self.odom_on = self.image_on = self.info_on = True
        self.image_delay = 0.0
        self.frozen_stamp = None
        self._stop = threading.Event()
        self._odom_pub = self.tester.create_publisher(Odometry, "odom", qos_profile_sensor_data)
        self._image_pub = self.tester.create_publisher(Image, "camera/image_raw",
                                                       qos_profile_sensor_data)
        self._info_pub = self.tester.create_publisher(CameraInfo, "camera/camera_info",
                                                      qos_profile_sensor_data)
        self.executor = MultiThreadedExecutor(num_threads=4, context=self.ctx)
        self.executor.add_node(self.tester)
        self._spin = threading.Thread(target=self.executor.spin, daemon=True)
        self._spin.start()
        self._feeder = threading.Thread(target=self._feed, daemon=True)
        self._feeder.start()


# ================= 닫힌 고리 가짜 로봇: dry_run=false 전체 경로 (실물 아님) =================
@pytest.mark.parametrize("marker_id, forward, heading_deg, left, target, timeout", [
    (3, 0.25, 5.0, 0.02, 0.18, 40.0),
    (2, 0.30, 8.0, 0.0, None, 90.0),
    (1, 0.20, 10.0, 0.0, None, 70.0),
])
def test_closed_loop_fake_robot(harness, marker_id, forward, heading_deg, left, target, timeout):
    marker, x, y, yaw = facing_marker(marker_id, forward, heading_deg, left)
    h = harness({"dry_run": False},
                sim=lambda ctx: SimPode([marker], x, y, yaw, context=ctx, namespace="pode1"))
    time.sleep(0.5)
    status, result, accepted, ended = h.run_goal(timeout=timeout)
    last = h.server.last_result
    assert status == GoalStatus.STATUS_SUCCEEDED, (last, h.feedback)
    assert result.success and h.feedback[-1] == "SETTLE"
    moved = [(v, w) for v, w in h.cmds_between(accepted - 0.1) if v or w]
    assert moved, "the full path must have driven the fake robot"
    p = h.server.params
    w_max = p.max_angular_side if marker_id == 1 else p.max_angular_park
    assert all(abs(v) <= p.max_linear + 1e-9 and abs(w) <= w_max + 1e-9 for v, w in moved)
    assert h.sim.min_forward > 0.06
    if target is not None:   # ID 3: 마커 앞 0.18 m에서 끝남(R6a)
        assert abs(h.sim.forward_to(marker_id) - target) < 0.015
    assert abs(result.error_x_cm) < 3.0 and abs(result.error_y_cm) < 3.0
    assert_quiet_after(h, ended)
    phases = [f for i, f in enumerate(h.feedback) if i == 0 or h.feedback[i - 1] != f]
    print(f"\nCLOSED_LOOP id={marker_id} start=({forward} m, {heading_deg} deg, left {left} m)"
          f" took={ended - accepted:.1f}s error=({result.error_x_cm:+.2f} cm,"
          f" {result.error_y_cm:+.2f} cm, {result.error_yaw_deg:+.2f} deg)"
          f" forward_to_marker={h.sim.forward_to(marker_id):.4f} m moving_cmds={len(moved)}"
          f" phases={phases}")
    if marker_id == 2:
        assert "ROTATE_180" in h.feedback and "REVERSE_PARKING" in h.feedback
    if marker_id == 1:
        assert {"ALIGN_WALL", "MOVE_WALL", "TURN_SIDE", "MOVE_SIDE"} <= set(h.feedback)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "signal":
        signal_check(sys.argv[2])
