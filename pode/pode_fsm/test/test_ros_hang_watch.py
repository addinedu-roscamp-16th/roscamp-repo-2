"""교착 감시 노드: heartbeat · odom · Nav2 취소 응답을 흉내 내고, pode_fsm 자리에는 빈 프로세스를 둔다.
진짜 교착으로 보는 것은 실험 기록에 있다."""
import json
import subprocess
import sys
import threading
import time

import pytest

pytest.importorskip("rclpy")
pytest.importorskip("fleet_interfaces.msg")
pytest.importorskip("nav2_msgs.action")

from action_msgs.msg import GoalInfo, GoalStatus, GoalStatusArray  # noqa: E402
from action_msgs.srv import CancelGoal  # noqa: E402
from conftest import CONTRACT, wait_until  # noqa: E402
from nav_msgs.msg import Odometry  # noqa: E402
from pode_fsm import hang_watch  # noqa: E402
from pode_fsm.contract import load_contract, to_ros_qos  # noqa: E402
from pode_fsm.hang import BeatFile, read_ticket, start_of  # noqa: E402
from rclpy.node import Node  # noqa: E402
from rclpy.qos import DurabilityPolicy, QoSProfile  # noqa: E402
from std_msgs.msg import Header  # noqa: E402

LOST_S = 1.5


class World(Node):
    """관제와 Nav2 자리: heartbeat와 odom을 내고 취소 요청에 답한다."""

    def __init__(self, servers=("follow_path", "navigate_to_pose", "backup")):
        super().__init__("world")
        contract = load_contract(str(CONTRACT))
        self.beating, self.speed, self.active, self.answers = True, 0.0, set(), True
        self.delay_s = 0.0
        self.asked = []
        self.release = threading.Event()
        self._beat = self.create_publisher(Header, contract.name("heartbeat"),
                                           to_ros_qos(contract.qos("heartbeat")))
        self._odom = self.create_publisher(Odometry, "/pode1/odom", 10)
        self.create_timer(0.2, lambda: self.beating and self._beat.publish(Header()))
        self.create_timer(0.05, self._tick)
        from rclpy.callback_groups import ReentrantCallbackGroup
        group = ReentrantCallbackGroup()
        latched = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self._status = {name: self.create_publisher(
            GoalStatusArray, f"/pode1/{name}/_action/status", latched) for name in servers}
        for name in servers:
            self.create_service(CancelGoal, f"/pode1/{name}/_action/cancel_goal",
                                lambda q, r, name=name: self._cancel(name, r),
                                callback_group=group)

    def _tick(self):
        msg = Odometry()
        msg.twist.twist.linear.x = self.speed
        self._odom.publish(msg)

    def status(self, name, code):
        self._status[name].publish(GoalStatusArray(status_list=[GoalStatus(status=code)]))

    def _cancel(self, name, response):
        self.asked.append(name)
        time.sleep(self.delay_s)
        if not self.answers:
            self.release.wait(20.0)
        if name in self.active:
            response.goals_canceling = [GoalInfo()]
        return response


@pytest.fixture
def scene(harness, tmp_path, monkeypatch):
    """돌고 있는 감시와, heartbeat를 받다가 멈춘 pode_fsm 자리의 프로세스."""
    monkeypatch.setattr(hang_watch, "start_gdb", lambda *_a: None)
    made = []

    def dummy():
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", "pode_fsm_node"])
        made.append(p)
        beat = BeatFile(tmp_path / "beat", pid=p.pid, start=start_of(p.pid))
        beat.mark(time.monotonic())
        return p, beat

    def begin(servers=("follow_path", "navigate_to_pose", "backup"), **params):
        world = harness.add(World(servers))
        p, beat = dummy()
        from rclpy.parameter import Parameter
        values = {"beat_file": str(tmp_path / "beat"), "dump_dir": str(tmp_path / "hang"),
                  "contract_file": str(CONTRACT), "lost_s": LOST_S, "after_gap_s": 6.0, **params}
        watch = harness.add(hang_watch.HangWatchNode(
            namespace="/pode1", parameter_overrides=[Parameter(k, value=v)
                                                     for k, v in values.items()]))
        # 감시가 heartbeat를 받기 시작한 뒤에 pode_fsm이 마지막으로 받은 것으로 둔다
        assert wait_until(lambda: watch._judge._last is not None, 10.0)
        beat.mark(time.monotonic())
        return world, watch, p, beat

    begin.dummy = dummy
    yield begin
    for node in harness.nodes:
        if isinstance(node, World):
            node.release.set()
    for p in made:
        p.kill()
        p.wait()


def test_it_waits_for_standing_then_saves_threads_and_kills_only_the_fsm(scene, tmp_path):
    world, _, p, _ = scene()
    world.speed = 0.1
    time.sleep(LOST_S + 2.5)
    assert p.poll() is None  # 움직이는 동안은 끄지 않는다
    world.speed = 0.0
    assert wait_until(lambda: p.poll() == -9, 8.0)
    assert {"follow_path", "navigate_to_pose", "backup"} <= set(world.asked)
    folder = next((tmp_path / "hang").iterdir())
    info = json.loads((folder / "info.json").read_text())
    assert info["pid"] == p.pid and info["threads"] == 1
    assert len((folder / "threads.txt").read_text().splitlines()) == 1
    assert read_ticket(tmp_path / "beat")["pid"] == p.pid


def test_it_does_not_restart_while_nav2_still_has_a_goal(scene):
    """장애물 앞에 잠깐 선 목표가 남으면 새 pode_fsm이 뜬 뒤 저절로 다시 움직일 수 있다."""
    world, _, p, _ = scene()
    world.active.add("follow_path")
    time.sleep(LOST_S + 3.5)
    assert p.poll() is None and world.asked.count("follow_path") >= 2
    world.active.clear()
    assert wait_until(lambda: p.poll() == -9, 8.0)


def test_it_does_not_restart_when_nav2_never_answers_the_cancel(scene):
    world, _, p, _ = scene()
    world.answers = False
    time.sleep(LOST_S + 7.0)
    assert p.poll() is None and world.asked


def test_a_goal_that_is_still_canceling_is_a_goal_left(scene):
    """이미 취소 중인 목표는 취소 답의 목록에 다시 나오지 않는다. 상태 토픽으로 본다."""
    world, _, p, _ = scene()
    world.status("follow_path", GoalStatus.STATUS_CANCELING)
    time.sleep(LOST_S + 3.5)
    assert p.poll() is None and world.asked
    world.status("follow_path", GoalStatus.STATUS_CANCELED)
    assert wait_until(lambda: p.poll() == -9, 8.0)


def test_a_goal_accepted_after_the_first_answer_is_seen(scene):
    world, _, p, _ = scene()
    world.speed = 0.1
    assert wait_until(lambda: world.asked.count("backup") >= 2, 8.0)  # 남은 목표가 없다는 답을 받았다
    world.active.add("backup")
    time.sleep(1.5)
    world.speed = 0.0
    time.sleep(3.0)
    assert p.poll() is None
    world.active.clear()
    assert wait_until(lambda: p.poll() == -9, 8.0)


def test_slow_cancel_answers_are_still_counted(scene):
    world, _, p, _ = scene()
    world.delay_s = 1.6
    assert wait_until(lambda: p.poll() == -9, 20.0)


def test_a_server_it_cannot_reach_may_still_hold_a_goal(scene):
    _, _, p, _ = scene(servers=("follow_path", "navigate_to_pose"))
    time.sleep(LOST_S + 7.0)
    assert p.poll() is None


def test_a_new_fsm_with_the_number_of_the_killed_one_is_watched(scene):
    _, watch, p, _ = scene()
    watch._killed = (p.pid, start_of(p.pid) - 1)
    assert wait_until(lambda: p.poll() == -9, 10.0)


def test_a_stall_of_the_watcher_does_not_withdraw_the_verdict(scene, monkeypatch):
    """12-23 실험: 의심한 순간 스스로 1.6 s 멈춰 판정을 풀고 after_gap_s를 다시 기다렸다."""
    _, watch, p, _ = scene(after_gap_s=30.0)
    real, suspected = watch._suspect, threading.Event()

    def slow(now, beat):
        suspected.set()
        real(now, beat)
        time.sleep(2.0)
    monkeypatch.setattr(watch, "_suspect", slow)
    # PC가 바빠 의심하기 전에 heartbeat가 끊기면 after_gap_s를 기다리는 것이 맞다. 보는 것은 의심한 뒤다
    assert suspected.wait(45.0)
    assert wait_until(lambda: p.poll() == -9, 12.0)


@pytest.mark.parametrize("step", ["_suspect", "_save"])
def test_an_answer_from_before_a_lost_link_is_not_used(scene, monkeypatch, step):
    """끊기기 전에 물은 취소의 답은, 그사이 새 목표가 들어왔을 수 있으므로 버리고 다시 묻는다."""
    world, watch, p, _ = scene(after_gap_s=30.0)
    real, passed = getattr(watch, step), threading.Event()

    def hold(now, beat):  # 이 단계 뒤에 묻는 취소에는 끊긴 동안에야 답한다
        real(now, beat)
        world.answers = False
        time.sleep(0.3)  # 이 단계 전에 물은 것이 닿은 뒤부터 센다
        world.asked.clear()
        passed.set()
    monkeypatch.setattr(watch, step, hold)
    assert passed.wait(10.0) and wait_until(lambda: len(set(world.asked)) == 3, 5.0)
    world.beating = False
    time.sleep(2.0)
    world.release.set()  # 남은 목표가 없다는 답
    time.sleep(0.5)
    monkeypatch.undo()
    monkeypatch.setattr(hang_watch, "start_gdb", lambda *_a: None)
    world.active.add("follow_path")
    asked, world.beating = len(world.asked), True
    saved = watch._dump
    assert (saved is not None) == (step == "_save")
    time.sleep(LOST_S + 2.5)
    assert p.poll() is None and watch._dump == saved  # 다음 단계로 가지 않았다
    assert len(world.asked) > asked
    world.active.clear()
    assert wait_until(lambda: p.poll() == -9, 8.0)


def test_a_lost_link_restarts_nothing(scene, tmp_path):
    world, _, p, _ = scene()
    world.beating = False
    time.sleep(LOST_S + 3.0)
    assert p.poll() is None
    world.beating = True  # 다시 이어진 뒤에는 after_gap_s 동안 기다린다
    time.sleep(3.0)
    assert p.poll() is None and read_ticket(tmp_path / "beat") is None


def test_a_dump_folder_that_cannot_be_made_does_not_stop_the_watch(scene, tmp_path):
    (tmp_path / "hang").write_text("not a folder")
    _, _, p, _ = scene()
    assert wait_until(lambda: p.poll() == -9, 10.0)
    assert "not saved" in read_ticket(tmp_path / "beat")["dump"]


def test_a_ticket_that_cannot_be_written_kills_nothing(scene, monkeypatch):
    def refuse(*_a):
        raise OSError("no space")
    monkeypatch.setattr(hang_watch, "write_ticket", refuse)
    _, watch, p, _ = scene()
    time.sleep(LOST_S + 3.5)  # 표 없이 끄면 아무도 다시 띄우지 않는다
    assert p.poll() is None
    monkeypatch.undo()
    monkeypatch.setattr(hang_watch, "start_gdb", lambda *_a: None)
    assert wait_until(lambda: p.poll() == -9, 10.0)


def test_after_the_restart_limit_it_judges_again_when_the_window_has_passed(scene):
    _, watch, p, _ = scene(restart_max=1, restart_window_s=12.0)
    assert wait_until(lambda: p.poll() == -9, 8.0)
    p2, _ = scene.dummy()
    time.sleep(LOST_S + 3.0)
    assert p2.poll() is None  # 한도에 걸려 그대로 둔다
    assert wait_until(lambda: p2.poll() == -9, 14.0)


def test_the_restarted_fsm_tells_the_fleet_until_it_has_been_heard(harness, tmp_path):
    """관제와 이어진(heartbeat를 받은) 뒤부터 세어 싣는다. 시작 자리 의심 글에 가리지 않는다."""
    from pode_fsm.hang import RESTARTED, read_beat, write_ticket
    from pode_fsm.node import RESTART_NOTE_SENDS, PodeFsmNode
    from probe import Probe
    path = tmp_path / "beat"
    write_ticket(path, 4827, 5.2, "/x")
    probe = harness.add(Probe(beat_hz=5.0))
    probe.beating = False
    fsm = harness.add(PodeFsmNode(parameter_overrides=harness.params(
        robot_id="pode1", contract_file=str(CONTRACT), beat_file=str(path))))
    fsm._start_note = "START_POSE_SUSPECT score=0.1"

    def notes():
        return [s.detail for _, s in list(probe.states)]
    assert wait_until(lambda: len(notes()) >= RESTART_NOTE_SENDS + 10, 20.0)
    assert notes()[-1].startswith(RESTARTED) and read_ticket(path) is None
    assert read_beat(path).count == 0
    # 몇 번 닿고 다시 끊기면 아직 다 알리지 못한 것이다
    assert wait_until(lambda: probe._beat.publish(Header()) or read_beat(path).count > 0, 10.0)
    seen = len(notes())
    assert wait_until(lambda: len(notes()) >= seen + RESTART_NOTE_SENDS + 10, 20.0)
    assert notes()[-1].startswith(RESTARTED)
    probe.beating = True
    assert wait_until(lambda: notes()[-1].startswith("START_POSE_SUSPECT"), 20.0)
    assert read_beat(path).count > 0


@pytest.mark.parametrize("restarted", [False, True])
def test_a_restarted_fsm_does_not_move_amcl_to_a_parking_slot(harness, tmp_path, restarted):
    """길 위에서 다시 뜬 것이므로 시작 자리 검사는 하되, 주차 자리로 다시 놓지는 않는다."""
    from pode_fsm.hang import write_ticket
    from pode_fsm.node import PodeFsmNode
    path = tmp_path / "beat"
    if restarted:
        write_ticket(path, 4827, 5.2, "/x")
    fsm = harness.add(PodeFsmNode(parameter_overrides=harness.params(
        robot_id="pode1", contract_file=str(CONTRACT), beat_file=str(path), loc_trust=True)))
    assert fsm._start.check.recover is not restarted
