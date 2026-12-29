# ---- pode_fsm 교착 감시 노드(별도 프로세스, 기본 끔) ----
"""pode_fsm이 통신 라이브러리 교착으로 멈추면 로봇이 선 것을 확인하고, 모든 스레드 위치를 파일로 남긴 뒤
pode_fsm만 끈다. 다시 띄우는 것은 launch가 한다(hang.py의 다시 띄우기 표가 있을 때만).

평소에는 heartbeat와 Nav2 목표 상태만 받는다. odom은 교착이 의심될 때만 받는다."""
from __future__ import annotations

import json
import shutil
import subprocess
import time
from dataclasses import fields
from pathlib import Path

import rclpy
from action_msgs.msg import GoalStatus, GoalStatusArray
from action_msgs.srv import CancelGoal
from nav_msgs.msg import Odometry
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, qos_profile_sensor_data
from std_msgs.msg import Header

from pode_fsm.contract import default_contract_path, load_contract, to_ros_qos
from pode_fsm.hang import (
    HangJudge,
    HangParams,
    drop_ticket,
    fsm_alive,
    kill_fsm,
    read_beat,
    write_ticket,
)

PERIOD_S = 0.5
CANCEL_PERIOD_S = 1.0
CANCEL_TIMEOUT_S = 5.0  # 답이 이만큼 없으면 다시 묻는다
CLEAR_FRESH_S = 3.0  # 남은 목표가 없다는 답을 이만큼만 믿는다(그 뒤 새 목표가 들어올 수 있다)
ACTIVE = (GoalStatus.STATUS_ACCEPTED, GoalStatus.STATUS_EXECUTING, GoalStatus.STATUS_CANCELING)
REPORT_PERIOD_S = 10.0


# ---- 스레드 위치 저장 ----
def save_proc(pid: int, folder: Path) -> int:
    """/proc에서 읽을 수 있는 것(이름, 상태, 기다리는 자리). gdb가 없거나 실패해도 남는다. 스레드 수를 돌려준다."""
    lines = []
    for task in sorted(Path(f"/proc/{pid}/task").iterdir(), key=lambda p: int(p.name)):
        def read(name, task=task):
            try:
                return (task / name).read_text().strip()
            except OSError:
                return "?"
        stat = read("stat").rsplit(")", 1)[-1].split()
        lines.append(f"{task.name} {read('comm')} state={stat[0] if stat else '?'} "
                     f"wchan={read('wchan')}")
    (folder / "threads.txt").write_text("\n".join(lines) + "\n")
    return len(lines)


def start_gdb(pid: int, folder: Path):
    gdb = shutil.which("gdb")
    if gdb is None:
        return None
    with open(folder / "gdb.txt", "wb") as out:
        return subprocess.Popen(
            [gdb, "-p", str(pid), "-batch", "-nx", "-ex", "set pagination off",
             "-ex", "thread apply all bt 60"],
            stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT)


# ---- Nav2에 남은 목표 모두 취소 ----
class CancelAll:
    """한 액션의 목표를 모두 취소해 달라고 되풀이하고, 남은 목표가 없는지 본다. 서버가 답하지 않으면 남은 것으로 본다."""

    def __init__(self, node: Node, action: str):
        self._client = node.create_client(CancelGoal, f"{action}/_action/cancel_goal")
        # 이미 취소 중인 목표는 취소 답의 목록에 나오지 않으므로 상태도 본다
        self._active = False
        self._status = node.create_subscription(
            GoalStatusArray, f"{action}/_action/status", self._on_status,
            QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL))
        self._future, self._asked, self._clear_at = None, -CANCEL_PERIOD_S, None

    def _on_status(self, msg: GoalStatusArray) -> None:
        self._active = any(s.status in ACTIVE for s in msg.status_list)

    def again(self) -> None:
        self._future, self._clear_at = None, None

    def clear(self, now: float, since: float) -> bool:
        """since보다 먼저 물은 것의 답은 버리고 다시 묻는다(그 뒤에 새 목표가 들어왔을 수 있다)."""
        if self._asked < since:
            self.again()
        if self._future is not None and self._future.done():
            answer, self._future = self._future.result(), None
            none_left = (answer is not None and answer.return_code == answer.ERROR_NONE
                         and not answer.goals_canceling)
            self._clear_at = now if none_left else None
        wait = CANCEL_PERIOD_S if self._future is None else CANCEL_TIMEOUT_S
        if now - self._asked >= wait and self._client.service_is_ready():
            self._asked, self._future = now, self._client.call_async(CancelGoal.Request())
        return (not self._active and self._clear_at is not None
                and now - self._clear_at <= CLEAR_FRESH_S)


class HangWatchNode(Node):
    def __init__(self, **kwargs):
        super().__init__("fsm_watch", **kwargs)
        declare = self.declare_parameter
        self.robot_id = str(declare("robot_id", self.get_namespace().strip("/") or "pode1").value)
        self._beat_file = str(declare("beat_file", "").value)
        if not self._beat_file:
            raise ValueError("beat_file is empty")
        self._dump_dir = Path(str(declare("dump_dir", "").value) or Path.home() / ".ros/fsm_hang")
        self._dump_timeout_s = float(declare("dump_timeout_s", 60.0).value)
        # 동작 없음으로 뜬 로봇은 바퀴도 odom도 없다: 선 것으로 본다
        self._no_motion = bool(declare("no_motion", False).value)
        self._odom_topic = str(declare("odom_topic", "odom").value)
        self._judge = HangJudge(HangParams(**{
            f.name: type(f.default)(declare(f.name, f.default).value)
            for f in fields(HangParams)}))
        contract = load_contract(str(declare("contract_file", "").value)
                                 or default_contract_path())
        self.create_subscription(Header, contract.name("heartbeat"),
                                 lambda _m: self._judge.heartbeat(time.monotonic()),
                                 to_ros_qos(contract.qos("heartbeat")))
        self._pid = 0          # 교착으로 보고 있는 pode_fsm
        self._gave_up = 0      # 다시 띄우기를 그만둔 pode_fsm
        self._killed = (0, 0)  # 끈 pode_fsm의 번호와 뜬 때
        self._odom_sub = None
        # 의심한 뒤에 만들면 그동안 감시가 멈추고, 상태를 늦게 안다
        self._cancels = [] if self._no_motion else [
            CancelAll(self, name) for name in ("follow_path", "navigate_to_pose", "backup")]
        self._report_at = 0.0
        self._gdb = None
        self._dump: str | None = None  # 스레드 위치를 남긴 폴더(못 남겼으면 그 사유)
        self._info: dict = {}
        self.create_timer(PERIOD_S, self._tick)
        self.get_logger().info(f"watching pode_fsm of {self.robot_id} through {self._beat_file}")

    # ---- 0.5 s마다: 판정 → 정지 확인 → 스레드 저장 → 끄기 ----
    def _tick(self) -> None:
        now = time.monotonic()
        beat = read_beat(self._beat_file)
        alive = beat is not None and fsm_alive(beat)
        if self._gdb is not None:
            self._wait_gdb(now)
            return
        if beat is not None and (beat.pid, beat.start) == self._killed:
            return
        if not self._judge.hung(now, beat, alive):
            if self._judge.convicted(beat, alive):
                return  # 통신이 끊겼다 이어지는 중이다. 판정은 둔 채 쉰다
            self._gave_up = 0
            if self._pid:
                self.get_logger().info(f"pode_fsm {self._pid} receives heartbeats again or is gone,"
                                       " nothing restarted")
                self._reset()
            return
        if self._gave_up == beat.pid and not self._judge.may_restart(now):
            return
        if self._pid != beat.pid:
            self._suspect(now, beat)
        if self._dump is None:
            if not self._still(now):
                return
            self._save(now, beat)
            return
        self._finish(now, beat)

    def _suspect(self, now: float, beat) -> None:
        self._reset()
        silent = self._judge.silent_s(now, beat)
        self.get_logger().error(f"pode_fsm {beat.pid} got no heartbeat for {silent:.1f} s while this"
                                " node did: it looks hung")
        if not self._judge.may_restart(now):
            self._gave_up = beat.pid
            self.get_logger().error("restarted too often, left as it is: a person has to look")
            return
        self._pid, self._report_at, self._gave_up = beat.pid, now, 0
        for c in self._cancels:
            c.again()
        self._info = {"robot": self.robot_id, "pid": beat.pid, "beats": beat.count,
                      "silent_s": round(silent, 2), "found_at": time.time()}
        if not self._no_motion:
            self._odom_sub = self.create_subscription(
                Odometry, self._odom_topic,
                lambda m: self._judge.odom(time.monotonic(), m.twist.twist.linear.x,
                                           m.twist.twist.angular.z), qos_profile_sensor_data)

    def _still(self, now: float) -> bool:
        if self._pid == 0:
            return False
        if self._no_motion:
            return True
        # 남은 Nav2 목표를 모두 취소한다: 새 pode_fsm은 옛 목표를 모르므로 남기면 저절로 다시 움직일 수 있다
        clear = [c.clear(now, self._judge.linked_since) for c in self._cancels]
        if all(clear) and self._judge.stopped(now):
            return True
        if now - self._report_at >= REPORT_PERIOD_S:
            self._report_at = now
            self.get_logger().error("pode_fsm looks hung but the robot is not confirmed stopped with"
                                    " no Nav2 goal left: waiting, not restarting")
        return False

    def _save(self, now: float, beat) -> None:
        stamp = time.strftime("%Y%m%d_%H%M%S")
        folder = self._dump_dir / f"{stamp}_{self.robot_id}_{beat.pid}"
        self._dump, self._info["stopped_at"], self._info["gdb"] = str(folder), time.time(), "not run"
        try:
            folder.mkdir(parents=True, exist_ok=True)
            self._info["threads"] = save_proc(beat.pid, folder)
            self._gdb = start_gdb(beat.pid, folder)
        except OSError as exc:  # 저장을 못 해도 로봇은 되살린다
            self._dump = f"nowhere, not saved: {exc}"
            self.get_logger().error(f"could not save threads: {exc}")
        self._gdb_until = now + self._dump_timeout_s
        for c in self._cancels:  # 끄기 직전에 남은 목표를 다시 확인한다
            c.again()

    def _wait_gdb(self, now: float) -> None:
        code = self._gdb.poll()
        if code is None and now < self._gdb_until:
            return
        if code is None:
            self._gdb.kill()  # gdb가 끝나면 붙어 있던 프로세스는 풀린다
            self._gdb.wait()
        self._info["gdb"] = "timed out" if code is None else f"exit {code}"
        self._gdb = None

    def _finish(self, now: float, beat) -> None:
        # 저장하는 사이 다시 움직였으면 설 때까지 기다린다
        if not self._still(now):
            return
        self._info["killed_at"] = time.time()
        try:
            write_ticket(self._beat_file, beat.pid, self._judge.silent_s(now, beat), self._dump)
        except OSError as exc:  # 표가 없으면 launch가 다시 띄우지 않으므로 끄지 않는다
            if now - self._report_at >= REPORT_PERIOD_S:
                self._report_at = now
                self.get_logger().error(f"could not write the restart ticket, not restarting: {exc}")
            return
        self.get_logger().error(f"restarting pode_fsm {beat.pid}, threads saved in {self._dump}")
        if kill_fsm(beat):
            self._killed = (beat.pid, beat.start)
            self._judge.restarted(now)
        else:  # 그사이 스스로 꺼졌다
            drop_ticket(self._beat_file)
        try:
            (Path(self._dump) / "info.json").write_text(json.dumps(self._info, indent=1))
        except OSError as exc:
            self.get_logger().error(f"could not save info: {exc}")
        self._reset()

    def _reset(self) -> None:
        self._pid, self._dump, self._info = 0, None, {}
        if self._odom_sub is not None:
            self.destroy_subscription(self._odom_sub)
            self._odom_sub = None
        self._judge.forget_odom()

    def destroy_node(self):
        if self._gdb is not None:
            self._gdb.kill()
        return super().destroy_node()


def main(args=None):
    rclpy.init(args=args)
    node = HangWatchNode()
    try:
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == "__main__":
    main()
