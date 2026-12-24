"""주행 관제 실행 창의 명령 실행: tmux · /proc · ss · ros2 CLI · stop_1cha.sh.

명령은 주입받은 실행기(Runner)로 돌려 시험에서 가짜로 바꾼다. ROS · tkinter를 import하지 않는다.
상태를 읽는 명령이 실패하면 "비었음"으로 보지 않고 CheckError를 낸다(실행을 막음).
설계: docs/superpowers/specs/2026-12-18-fleet-launcher-design.md
"""
from __future__ import annotations

import os
import shlex
import signal
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

from fleet_launcher_core import (
    ESTOP_PORT,
    NET_TIMEOUT_S,
    SESSION,
    WINDOW,
    Choice,
    Observation,
    Proc,
    descendants,
    is_exe,
    network_verdict,
    owner_session,
    parse_names,
    read_procs,
)

Runner = Callable[[list[str], float], "subprocess.CompletedProcess[str]"]

FLEET_EXE = "fleet_manager_node"
ESTOP_EXE = "estop_node"
STOP_TIMEOUT_S = 60
SPIN_TIME_S = 4
SPLIT = "---SERVICES---"
# tmux 서버가 없을 때의 글(세션 없음으로 봄). 그 밖의 실패는 CheckError.
NO_SERVER = ("no server running", "No such file or directory")
NO_SESSION = ("can't find session",)
NET_FAIL = f"망의 노드 목록을 {NET_TIMEOUT_S}초 안에 읽지 못했습니다. 디스커버리 서버 주소와 망을 확인하세요"
NET_ERROR = "망의 노드 목록을 읽지 못했습니다({}). 디스커버리 서버 주소와 망을 확인하세요"


class CheckError(Exception):
    """상태를 읽는 명령이 실패함."""


def child_env() -> dict[str, str]:
    """자식 환경. TMUX · TMUX_SOCKET을 지워 조회 · 시작 · 정지가 늘 기본 소켓을 쓰게 한다."""
    return {k: v for k, v in os.environ.items() if k not in ("TMUX", "TMUX_PANE", "TMUX_SOCKET")}


def default_runner(cmd: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
    """새 프로세스 그룹으로 돌리고, 시간이 넘으면 그룹째 끝낸다(검사 셸 아래 ros2 CLI까지)."""
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            env=child_env(), start_new_session=True)
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_group(proc)
        raise
    return subprocess.CompletedProcess(cmd, proc.returncode, out, err)


def _kill_group(proc: subprocess.Popen) -> None:
    for sig, wait in ((signal.SIGTERM, 2), (signal.SIGKILL, 2)):
        try:
            os.killpg(proc.pid, sig)
        except ProcessLookupError:
            break
        try:
            proc.communicate(timeout=wait)
            break
        except subprocess.TimeoutExpired:
            continue


def _has(text: str, words: tuple[str, ...]) -> bool:
    return any(w in text for w in words)


class Probe:
    """이 PC의 상태를 읽고 세션을 켜고 끈다."""

    def __init__(self, repo: Path, run: Runner = default_runner, proc_root: Path = Path("/proc")):
        self.repo = repo
        self.run = run
        self.proc_root = proc_root
        self.clock = time.time   # 세션 나이 계산용(시험에서 바꿈)

    def _tmux(self, *args: str, timeout: float = 5) -> subprocess.CompletedProcess[str]:
        return self.run(["tmux", *args], timeout)

    def session_exists(self) -> bool:
        r = self._tmux("has-session", "-t", f"={SESSION}")
        if r.returncode == 0:
            return True
        if _has(r.stderr, NO_SESSION + NO_SERVER):
            return False
        raise CheckError(f"tmux: {r.stderr.strip()}")

    def pane_sessions(self) -> dict[int, str]:
        r = self._tmux("list-panes", "-a", "-F", "#{pane_pid} #{session_name}")
        if r.returncode != 0:
            if _has(r.stderr, NO_SERVER):
                return {}
            raise CheckError(f"tmux: {r.stderr.strip()}")
        panes = {}
        for line in r.stdout.splitlines():
            pid, _, name = line.partition(" ")
            if pid.isdigit():
                panes[int(pid)] = name
        return panes

    def session_age(self) -> float | None:
        """세션이 생긴 지 몇 초. 읽지 못하면 None(판단을 돕는 값이라 실패로 보지 않음)."""
        r = self._tmux("display-message", "-p", "-t", f"={SESSION}:", "#{session_created}")
        try:
            return max(0.0, self.clock() - float(r.stdout.strip()))
        except ValueError:
            return None

    def session_panes(self) -> list[int]:
        r = self._tmux("list-panes", "-s", "-t", f"={SESSION}", "-F", "#{pane_pid}")
        if r.returncode != 0:
            raise CheckError(f"tmux: {r.stderr.strip()}")
        return [int(x) for x in r.stdout.split() if x.isdigit()]

    def procs(self) -> list[Proc]:
        try:
            return read_procs(self.proc_root)
        except OSError as e:
            raise CheckError(f"프로세스 목록: {e}") from e

    def port_busy(self, port: int) -> bool:
        r = self.run(["ss", "-ltnH", f"sport = :{port}"], 5)
        if r.returncode != 0 or r.stderr.strip():
            raise CheckError(f"포트 {port}: {r.stderr.strip() or r.returncode}")
        return any(line.strip() for line in r.stdout.splitlines())

    def network(self, ws: Path, server: str) -> tuple[set[str], set[str]] | None:
        q = shlex.quote
        script = "\n".join([
            f"cd {q(str(self.repo))} && export IPONIC_REPO={q(str(self.repo))} "
            f"IPONIC_WS={q(str(ws))} FLEET_DS={q(server)} FLEET_DOMAIN_ID=6 FLEET_LOCAL=0 && "
            "source tools/run/pane_env.sh super real >/dev/null || exit 1",
            "t=$(mktemp -d) || exit 1",
            "trap 'rm -rf \"$t\"' EXIT",
            # 두 목록을 함께 읽어 시간 제한의 여유를 둔다(차례로 읽으면 spin 시간이 두 번)
            f'ros2 node list --no-daemon --spin-time {SPIN_TIME_S} >"$t/n" & n=$!',
            # 숨은 서비스를 넣어야 액션 서버(…/_action/send_goal)가 보인다
            f"ros2 service list --no-daemon --spin-time {SPIN_TIME_S} --include-hidden-services"
            ' >"$t/s" || exit 1',
            'wait "$n" || exit 1',
            f'cat "$t/n"; echo {SPLIT}; cat "$t/s"'])
        try:
            r = self.run(["bash", "-c", script], NET_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            return None
        if r.returncode != 0 or SPLIT not in r.stdout:
            lines = [x for x in r.stderr.strip().splitlines() if x.strip()]
            raise CheckError(lines[-1][-160:] if lines else f"종료 코드 {r.returncode}")
        nodes, _, services = r.stdout.partition(SPLIT)
        return parse_names(nodes), parse_names(services)

    def start(self, command: str) -> None:
        r = self._tmux("new-session", "-d", "-P", "-F", "#{pane_id}", "-s", SESSION, "-n", WINDOW,
                       "-c", str(self.repo), "bash")
        pane = r.stdout.strip()
        if r.returncode != 0 or not pane:
            raise RuntimeError(f"tmux 세션을 만들지 못했습니다: {r.stderr.strip()}")
        for keys in (["-l", command], ["Enter"]):
            r = self._tmux("send-keys", "-t", pane, *keys)
            if r.returncode != 0:
                self._tmux("kill-session", "-t", f"={SESSION}")   # 반쯤 만든 세션을 남기지 않는다
                raise RuntimeError(f"tmux 창에 명령을 보내지 못했습니다: {r.stderr.strip()}")

    def stop(self) -> None:
        self.run([str(self.repo / "tools/run/stop_1cha.sh"), SESSION], STOP_TIMEOUT_S)


def observe(p: Probe) -> Observation:
    """세션이 있는지, 그 세션 창 셸의 자손으로 주행 관제 · 비상정지가 도는지."""
    if not p.session_exists():
        return Observation(False, False, False)
    procs = p.procs()
    mine = descendants(p.session_panes(), procs)
    running = {x.pid: x.argv for x in procs if x.pid in mine}
    return Observation(True, any(is_exe(a, FLEET_EXE) for a in running.values()),
                       any(is_exe(a, ESTOP_EXE) for a in running.values()), p.session_age())


def local_blockers(p: Probe) -> list[str]:
    """이 PC 안에서 실행을 막는 까닭."""
    try:
        if p.session_exists():
            return ["이미 실행 중입니다"]
        procs = p.procs()
        panes = p.pane_sessions()
        blockers = []
        for exe, what in ((FLEET_EXE, "주행 관제가"), (ESTOP_EXE, "비상정지가")):
            for proc in procs:
                if not is_exe(proc.argv, exe):
                    continue
                owner = owner_session(proc.pid, procs, panes)
                if owner:
                    tail = f"(tmux 세션 {owner}). 그 세션을 먼저 끄세요"
                else:
                    tail = f"(프로세스 {proc.pid}). 먼저 끄세요"
                blockers.append(f"이 PC에서 {what} 이미 돌고 있습니다{tail}")
        estop_told = any("비상정지가" in b for b in blockers)
        if not estop_told and p.port_busy(ESTOP_PORT):
            blockers.append(f"비상정지 포트 {ESTOP_PORT}을 다른 프로그램이 쓰고 있습니다")
        return blockers
    except CheckError as e:
        return [f"이 PC의 상태를 확인하지 못했습니다({e}). 실행하지 않습니다"]


def prechecks(p: Probe, c: Choice, ws: Path) -> tuple[list[str], list[str]]:
    """(막는 까닭, 알림). 로컬 → 망 → 로컬 한 번 더(망을 읽는 동안 다른 주행 관제가 떴을 때)."""
    blockers = local_blockers(p)
    if blockers:
        return blockers, []
    try:
        lists = p.network(ws, c.server)
    except CheckError as e:
        return [NET_ERROR.format(e)], []
    if lists is None:
        return [NET_FAIL], []
    blockers, notes = network_verdict(lists[0], lists[1], c)
    if blockers:
        return blockers, notes
    return local_blockers(p), notes
