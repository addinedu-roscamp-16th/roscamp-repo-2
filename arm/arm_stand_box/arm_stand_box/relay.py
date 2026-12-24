# ---- 상자 세우기용 Pi 중계를 켜고, 쓸 수 있는지 확인하고, 끈다 ----
#
# ssh 하나가 중계 실행과 터널을 함께 맡는다. 그래서 중계는 Pi 안(127.0.0.1)에서만 받고, ssh가 끝나면 중계도 끝난다.
# 중계 코드(pi/jetcobot_relay.py)는 그때그때 보내므로 Pi에 설치할 것이 없다.
#
# 켤 때  : 잠금 · 포트 확인 → 중계 시작 → 터널로 ping · 관절각 · 멈춤 확인
# 끌 때  : Ctrl-C → 중계가 팔을 세우고 관절각이 더 안 바뀌는지 본 뒤 "[RELAY_CLOSED] still=True"를 냄 → 종료
# 끊기면 : ssh가 약 3 s 안에 끝난다. Pi 쪽은 연결 끊김 · watchdog으로 팔을 세우고, 요청이 없으면 스스로 끝난다.
from __future__ import annotations

import base64
import shlex
import socket
import subprocess
import threading
import time
import uuid

from arm_stand_box.robot import Robot, RobotError

LISTENING = "relay listening "
CLOSED = "[RELAY_CLOSED] still="
ARM_IN_USE = "[ARM_IN_USE]"
HOLD_LEFT = ".hold: the arm was left away from home"
START_TIMEOUT_S = 20.0

# start()의 답
READY, STOPPED, REFUSED = "ready", "stopped", "refused"
# REFUSED일 때 Relay.refused_by에 남기는 까닭(stand_state의 detail에 그대로 씀)
ARM_BUSY, HOLD_FILE, ARM_MOVING, RELAY_DOWN = "ARM_IN_USE", "HOLD_FILE", "ARM_MOVING", "RELAY_DOWN"


def free_port() -> int:
    with socket.create_server(("127.0.0.1", 0)) as server:
        return server.getsockname()[1]


def ssh_command(host, python, source, args, options) -> list:
    """파이썬 코드 source를 Pi에서 돌리는 ssh 명령. -tt: stdin으로 보낸 Ctrl-C가 Pi 쪽 python에 SIGINT로 간다."""
    encoded = base64.b64encode(source.encode("utf-8")).decode("ascii")
    code = f"import base64; exec(base64.b64decode('{encoded}'))"
    return ["ssh", "-tt", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", *options, host,
            " ".join([python, "-u", "-c", shlex.quote(code), *map(shlex.quote, args)])]


def stop(process) -> bool:
    """Ctrl-C를 보내 중계가 팔을 세우고 끝나게 한다. 안 끝나면 ssh를 끊는다. → 스스로 끝났는가."""
    try:
        process.stdin.write("\x03")
        process.stdin.flush()
    except OSError:
        pass
    for wait_s, act in ((5.0, process.terminate), (2.0, process.kill)):
        try:
            process.wait(timeout=wait_s)
            return wait_s == 5.0
        except subprocess.TimeoutExpired:
            act()
    process.wait()
    return False


class Relay:
    """세우기 한 번에 하나. start()가 READY가 아니어도 close()를 부른다."""

    def __init__(self, source, host, python, serial, baud, lock_file, port, max_step_deg, dry_run,
                 idle_exit_s, return_home, log, refuse_hold=False):
        self.session = uuid.uuid4().hex
        self.address = ("127.0.0.1", free_port(), self.session)
        self._dry_run, self._max_step_deg, self._log = dry_run, max_step_deg, log
        args = ["--host", "127.0.0.1", "--port", str(port), "--serial", serial, "--baud", str(baud),
                "--lock-file", lock_file, "--max-step-deg", str(max_step_deg),
                "--idle-exit-s", str(idle_exit_s), "--session", self.session]
        self._command = ssh_command(
            host, python, source, 
            args + ["--dry-run"] * dry_run + ["--return-home"] * return_home + ["--refuse-hold"] * refuse_hold,
            ["-o", "ExitOnForwardFailure=yes", "-o", "ServerAliveInterval=1",
             "-o", "ServerAliveCountMax=3",
             "-L", f"127.0.0.1:{self.address[1]}:127.0.0.1:{port}"])
        self._process = None
        self._reader = None
        self._marks = set()
        self._listening = threading.Event()
        self.refused_by = ""               # REFUSED의 까닭: ARM_BUSY · HOLD_FILE · ARM_MOVING · RELAY_DOWN
        self.hold = None                   # 켤 때 Pi에 .hold가 있었는가(READY일 때만 앎)

    def start(self, should_stop) -> str:
        """켜고, 쓸 수 있을 때까지 기다린다. 여기서는 팔에 움직임 명령을 보내지 않는다."""
        if should_stop():
            return STOPPED
        # 새 세션: 터미널의 Ctrl-C가 ssh를 먼저 죽이지 않게 한다. 끄는 순서는 close()가 정한다.
        self._process = subprocess.Popen(
            self._command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, bufsize=1, start_new_session=True)
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()
        deadline = time.monotonic() + START_TIMEOUT_S
        while not self._listening.wait(0.05):
            if should_stop():
                return STOPPED
            if self._process.poll() is not None:
                self._reader.join(timeout=1.0)
                if HOLD_LEFT in self._marks:
                    return self._refuse("팔이 HOME 밖에 남았다는 표시(.hold)가 있습니다", HOLD_FILE)
                if ARM_IN_USE in self._marks:
                    return self._refuse("다른 프로그램이 팔을 쓰고 있습니다", ARM_BUSY)
                return self._refuse(f"중계가 켜지지 않았습니다(종료 코드 {self._process.returncode})")
            if time.monotonic() > deadline:
                return self._refuse(f"중계가 {START_TIMEOUT_S:.0f} s 안에 켜지지 않았습니다")
        problem = self._check()
        if problem:
            return self._refuse(*problem)
        return STOPPED if should_stop() else READY

    def _check(self) -> tuple:
        """터널 끝의 중계가 방금 켠 것인지, 팔이 답하고 멈춰 있는지. → (문제, 까닭) 또는 ()."""
        robot = None
        try:
            robot = Robot(*self.address[:2])
            info = robot.call("ping")
            if info.get("session") != self.session:
                return ("터널 끝에 있는 것이 방금 켠 중계가 아닙니다",)
            if info["dry_run"] != self._dry_run or info["max_step_deg"] < self._max_step_deg:
                return (f"중계 설정이 다릅니다: {info}",)
            self.hold = bool(info.get("hold"))
            robot.call("get_angles")
            if robot.call("is_moving")["moving"]:
                return "팔이 이미 움직이고 있습니다", ARM_MOVING
        except RobotError as exc:
            return (f"중계나 팔이 답하지 않습니다: {exc}",)
        finally:
            if robot is not None:
                robot.close()
        return ()

    def close(self) -> bool:
        """중계를 끈다. → 팔이 선 것과 중계가 끝난 것을 확인했는가."""
        if self._process is None:
            return True
        ended_itself = stop(self._process)
        self._reader.join(timeout=1.0)
        if CLOSED + "True" in self._marks:
            return True
        # 요청을 받기 전에 스스로 끝났으면 팔에 보낸 것이 없다.
        return ended_itself and not self._listening.is_set()

    def _refuse(self, why, code=RELAY_DOWN) -> str:
        self.refused_by = code
        self._log.error(f"상자 세우기를 시작하지 않습니다: {why}")
        return REFUSED

    def _read(self):
        for line in self._process.stdout:
            line = line.rstrip("\r\n")
            self._log.info(f"[중계] {line}")
            for mark in (ARM_IN_USE, HOLD_LEFT, CLOSED + "True"):
                if mark in line:
                    self._marks.add(mark)
            if line.startswith(LISTENING):
                self._listening.set()
