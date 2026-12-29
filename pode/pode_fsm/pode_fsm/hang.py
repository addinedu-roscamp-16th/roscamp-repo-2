# ---- pode_fsm 교착 감지: heartbeat 기록 파일, 판정, 다시 띄우기 표(ROS 없음) ----
"""pode_fsm이 heartbeat를 받은 때를 DDS를 거치지 않고 로컬 파일로 넘기고, 감시 프로그램이 그것으로 교착을 가른다.

감시 쪽에는 heartbeat가 꾸준히 오는데 pode_fsm만 받지 못할 때만 교착이다. 둘 다 못 받으면 통신 두절이다."""
from __future__ import annotations

import ctypes
import json
import math
import os
import signal
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

RESTARTED = "FSM_RESTARTED"  # RobotState.detail 앞 글: 교착으로 다시 떴다
NODE_EXE = "pode_fsm_node"
PR_SET_PTRACER = 0x59616D61
LINE = 80  # 한 줄 길이를 고정해 덮어쓴다


# ---- heartbeat 기록 파일 ----
class Beat(NamedTuple):
    pid: int
    count: int  # 받은 횟수(0이면 아직 못 받음)
    at: float   # 마지막으로 받은 때(monotonic)
    start: int  # 프로세스가 뜬 때(/proc의 틱). 번호가 다시 쓰인 것을 가른다


def _stat(pid: int) -> list[str]:
    """/proc/<pid>/stat에서 이름 뒤의 칸들([0]은 상태, [19]는 뜬 때)."""
    return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()


def start_of(pid: int) -> int:
    return int(_stat(pid)[19])


class BeatFile:
    def __init__(self, path: str | Path, pid: int | None = None, start: int | None = None):
        self._pid, self._count, self._at = pid or os.getpid(), 0, 0.0
        self._start = start_of(self._pid) if start is None else start
        new = Path(f"{path}.{self._pid}")
        self._fd = os.open(new, os.O_RDWR | os.O_CREAT | os.O_TRUNC, 0o600)
        self._write(0.0)
        os.replace(new, path)  # 앞 프로그램이 남긴 파일을 한 번에 갈아 끼운다

    def fresh(self, now: float, within_s: float = 1.0) -> bool:
        """지금 heartbeat가 오고 있는지(관제와 이어져 있는지)."""
        return self._count > 0 and now - self._at <= within_s

    def mark(self, now: float) -> None:
        self._count, self._at = self._count + 1, now
        self._write(now)

    def _write(self, at: float) -> None:
        body = f"{self._pid} {self._start} {self._count} {at:.3f}"
        os.pwrite(self._fd, f"{body} {zlib.crc32(body.encode()):08x}".ljust(LINE).encode(), 0)

    def close(self) -> None:
        os.close(self._fd)


def beat_file_of(namespace: str) -> Path:
    """로봇마다 하나인 heartbeat 기록 파일 자리. 이 PC 안에서만 쓴다."""
    domain = os.environ.get("ROS_DOMAIN_ID", "0")
    return Path("/dev/shm") / f"pode_fsm_{os.getuid()}_{domain}_{namespace.strip('/')}"


def read_beat(path: str | Path) -> Beat | None:
    """쓰는 도중에 읽어 어긋난 줄이면 None."""
    try:
        body, crc = Path(path).read_text(encoding="ascii").strip().rsplit(" ", 1)
        if int(crc, 16) != zlib.crc32(body.encode()):
            return None
        pid, start, count, at = body.split()
        return Beat(int(pid), int(count), float(at), int(start))
    except (OSError, ValueError):
        return None


def allow_dump(launcher: int) -> bool:
    """같은 launch가 띄운 감시 프로그램(과 그 gdb)이 이 프로세스의 스레드를 읽게 한다(Yama ptrace_scope 1)."""
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        return libc.prctl(PR_SET_PTRACER, ctypes.c_ulong(launcher), 0, 0, 0) == 0
    except (OSError, AttributeError):
        return False


def fsm_alive(beat: Beat) -> bool:
    """기록 파일을 쓴 그 pode_fsm이 아직 도는지. 끝났거나 번호가 다시 쓰였으면 False."""
    try:
        cmd = Path(f"/proc/{beat.pid}/cmdline").read_bytes()
        stat = _stat(beat.pid)
        return NODE_EXE.encode() in cmd and stat[0] != "Z" and int(stat[19]) == beat.start
    except (OSError, IndexError, ValueError):
        return False


def kill_fsm(beat: Beat) -> bool:
    """그 pode_fsm만 끈다. pidfd로 잡고 확인하므로 사이에 번호가 바뀌어도 다른 프로세스는 건드리지 않는다.
    교착이면 SIGTERM으로는 끝나지 않는다."""
    try:
        fd = os.pidfd_open(beat.pid)
    except OSError:
        return False
    try:
        if not fsm_alive(beat):
            return False
        signal.pidfd_send_signal(fd, signal.SIGKILL)
        return True
    except OSError:
        return False
    finally:
        os.close(fd)


# ---- 다시 띄우기 표: 감시가 남기고, launch가 확인하고, 새로 뜬 pode_fsm이 가져간다 ----
def ticket_path(beat_path: str | Path) -> Path:
    return Path(f"{beat_path}.restart")


def write_ticket(beat_path: str | Path, pid: int, silent_s: float, dump: str) -> None:
    path = ticket_path(beat_path)
    tmp = Path(f"{path}.tmp")
    tmp.write_text(json.dumps({"pid": pid, "silent_s": round(silent_s, 1), "dump": dump}))
    os.replace(tmp, path)


def read_ticket(beat_path: str | Path) -> dict | None:
    try:
        ticket = json.loads(ticket_path(beat_path).read_text())
        return ticket if isinstance(ticket, dict) and isinstance(ticket.get("pid"), int) else None
    except (OSError, ValueError):
        return None


def drop_ticket(beat_path: str | Path) -> None:
    ticket_path(beat_path).unlink(missing_ok=True)


def take_ticket(beat_path: str | Path) -> dict | None:
    ticket = read_ticket(beat_path)
    drop_ticket(beat_path)
    return ticket


def killed_by_watch(beat_path: str | Path, pid: int, returncode: int) -> bool:
    """감시가 다시 띄우려고 표를 남기고 끈 프로세스인지. launch가 본다."""
    ticket = read_ticket(beat_path)
    return ticket is not None and ticket["pid"] == pid and returncode == -signal.SIGKILL


def restart_note(ticket: dict) -> str:
    return (f"{RESTARTED} pode_fsm {ticket['pid']} got no heartbeat for {ticket.get('silent_s')} s"
            f" while the watcher did, threads saved in {ticket.get('dump')}")


# ---- 판정 ----
@dataclass(frozen=True)
class HangParams:
    lost_s: float = 5.0        # pode_fsm이 이만큼 못 받고 감시는 계속 받았으면 교착
    after_gap_s: float = 30.0  # 감시도 끊겼다가 이어졌으면 다시 찾을 시간을 이만큼 준다
    gap_s: float = 1.5         # 감시 쪽 heartbeat 사이가 이보다 벌어지면 끊긴 것
    still_s: float = 1.0       # 이만큼 계속 서 있어야 선 것
    odom_fresh_s: float = 0.5
    stopped_speed_mps: float = 0.01
    stopped_turn_rps: float = 0.03
    restart_max: int = 3       # restart_window_s 안에 이만큼 다시 띄웠으면 더 하지 않는다
    restart_window_s: float = 600.0


class HangJudge:
    def __init__(self, params: HangParams = HangParams()):
        self.p = params
        self._last = self._since = None  # 감시 쪽 heartbeat: 마지막, 끊기지 않고 이어진 시작
        self._verdict = None  # 교착으로 판정한 pode_fsm(번호, 뜬 때, 받은 횟수)
        self._odom_at = self._still_since = None
        self._restarts: list[float] = []

    def heartbeat(self, now: float) -> None:
        if self._last is None or now - self._last > self.p.gap_s:
            self._since = now
        self._last = now

    @property
    def linked_since(self) -> float:
        """감시 쪽 heartbeat가 끊기지 않고 이어진 시작. 이보다 먼저 들은 것은 끊기기 전의 일이다."""
        return -math.inf if self._since is None else self._since

    def odom(self, now: float, v: float, w: float) -> None:
        # 숫자가 아닌 속도(NaN)는 선 것으로 보지 않는다
        moving = not (abs(v) <= self.p.stopped_speed_mps and abs(w) <= self.p.stopped_turn_rps)
        late = self._odom_at is None or now - self._odom_at > self.p.odom_fresh_s
        self._odom_at = now
        if moving:
            self._still_since = None
        elif late or self._still_since is None:
            self._still_since = now

    def forget_odom(self) -> None:
        self._odom_at = self._still_since = None

    def silent_s(self, now: float, beat: Beat) -> float:
        return now - beat.at

    def convicted(self, beat: Beat | None, alive: bool) -> bool:
        """교착으로 판정한 뒤 heartbeat를 하나도 받지 못한 채 떠 있는지."""
        return alive and beat is not None and (beat.pid, beat.start, beat.count) == self._verdict

    def hung(self, now: float, beat: Beat | None, alive: bool) -> bool:
        """교착이고 지금 감시에 heartbeat가 오는지. 판정은 pode_fsm이 heartbeat를 받아야 풀리고, 통신이 끊긴 동안은 쉰다."""
        if beat is None or beat.count == 0 or not alive:
            return False  # 아직 한 번도 못 받았거나 이미 꺼진 것은 교착으로 보지 않는다
        if self._last is None or now - self._last > self.p.gap_s:
            return False  # 감시도 못 받는다: 통신 두절
        # 같은 이어짐 안에서 pode_fsm도 받다가 멈췄으면 짧게, 끊겼다 이어진 뒤면 길게 본다
        short = self._since <= beat.at or self.convicted(beat, alive)
        if now - max(self._since, beat.at) < (self.p.lost_s if short else self.p.after_gap_s):
            return False
        self._verdict = (beat.pid, beat.start, beat.count)
        return True

    def stopped(self, now: float) -> bool:
        return (self._odom_at is not None and now - self._odom_at <= self.p.odom_fresh_s
                and self._still_since is not None and now - self._still_since >= self.p.still_s)

    def may_restart(self, now: float) -> bool:
        self._restarts = [t for t in self._restarts if now - t < self.p.restart_window_s]
        return len(self._restarts) < self.p.restart_max

    def restarted(self, now: float) -> None:
        self._restarts.append(now)
