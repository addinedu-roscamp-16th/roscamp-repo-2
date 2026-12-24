"""운영 화면의 상태 읽기와 허용된 명령 실행: docker · tmux · /proc · ss · HTTP · TCP.

명령은 주입받은 실행기로 돌려 시험에서 가짜로 바꾼다. ROS를 import하지 않는다.
상태를 읽는 명령이 실패하면 "꺼짐"이 아니라 "확인 불가"로 본다.
설계: docs/superpowers/specs/2026-12-22-lan-container-operations-design.md 2장 · 4장
계획: docs/superpowers/plans/2026-12-22-ops-screen.md Task 5
"""
from __future__ import annotations

import json
import socket
import subprocess
import sys
import time
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

# 주행 관제 실행 창의 코드(tools/run)를 그대로 쓴다. PYTHONPATH 없이 띄워도 찾게 한다
_RUN_DIR = str(Path(__file__).resolve().parents[1] / "run")
if _RUN_DIR not in sys.path:
    sys.path.insert(0, _RUN_DIR)

from fleet_launcher_core import (  # noqa: E402
    SESSION,
    SETTINGS_REL,
    Proc,
    default_server,
    is_exe,
    load_settings,
    owner_session,
    status_from,
)
from fleet_launcher_sys import FLEET_EXE, CheckError, Probe, Runner, default_runner, observe  # noqa: E402
from ops_core import (  # noqa: E402
    BRIDGE_CONTAINER,
    BRIDGE_PORT,
    DB_VOLUME,
    LOG_TAIL,
    Action,
    BridgeState,
    DbState,
    FleetState,
    Health,
    OpsState,
)

Exec = Callable[[list[str], float, Mapping[str, str]], "subprocess.CompletedProcess[str]"]

READ_TIMEOUT_S = 10
DB_TIMEOUT_S = 120
BRIDGE_TIMEOUT_S = 900
HTTP_TIMEOUT_S = 2.0
TCP_TIMEOUT_S = 1.0
DETAIL_LINES = 20
SNAPSHOT_URL = f"http://127.0.0.1:{BRIDGE_PORT}/api/snapshot?view=admin"
NO_OBJECT = "no such object"   # docker 판마다 "Error: No such object" · "error: no such object"
REAL_UNCONFIRMED = "실물 망 확인이 없어 켜지 않습니다"


def is_bridge_argv(argv: Sequence[str]) -> bool:
    """python 인터프리터가 `-m service_bridge.main`으로 도는지(grep 등 이름만 든 도구는 아님)."""
    if not argv or not Path(argv[0]).name.startswith("python"):
        return False
    return any(a == "-m" and b == "service_bridge.main" for a, b in zip(argv, argv[1:], strict=False))


def _http_json(url: str, timeout: float) -> dict | None:
    """GET 해서 JSON 객체. 응답 없음 · 200 아님 · JSON 아님이면 None."""
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:   # noqa: S310 (127.0.0.1 고정 주소)
            if r.status != 200:
                return None
            data = json.loads(r.read().decode("utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _tcp_ok(addr: str, timeout: float) -> bool:
    host, _, port = addr.rpartition(":")
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except (OSError, ValueError):
        return False


def _tail(text: str, n: int) -> str:
    return "\n".join(text.splitlines()[-n:])


def _reason(r: subprocess.CompletedProcess[str]) -> str:
    lines = [x for x in r.stderr.strip().splitlines() if x.strip()]
    return lines[-1][-160:] if lines else f"종료 코드 {r.returncode}"


class OpsProbe:
    """이 PC의 DB · 브리지 · 주행 관제 · 디스커버리 서버 상태를 읽고, 허용된 조작만 실행한다."""

    def __init__(self, repo: Path, run: Runner = default_runner, proc_root: Path = Path("/proc"),
                 http_get: Callable[[str, float], dict | None] = _http_json,
                 tcp_ok: Callable[[str, float], bool] = _tcp_ok, home: Path | None = None,
                 exec_cmd: Exec | None = None):
        self.repo = repo
        self.run = run
        self.proc_root = proc_root
        self.http_get = http_get
        self.tcp_ok = tcp_ok
        self.home = home if home is not None else Path.home()
        self.exec_cmd = exec_cmd or self._default_exec
        self.clock = time.time
        self.compose = ["docker", "compose", "-f", str(repo / "design/db/compose.yaml")]
        self.script = str(repo / "tools/run/bridge_docker.sh")

    # ---- 실행기 ----

    def _default_exec(self, cmd: list[str], timeout: float,
                      env: Mapping[str, str]) -> subprocess.CompletedProcess[str]:
        return subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                              timeout=timeout, env=dict(env), cwd=self.repo)

    def _read(self, cmd: list[str]) -> subprocess.CompletedProcess[str]:
        """상태 읽기. 시간 초과 · 실행 실패도 실패한 결과로 돌려준다(예외를 내지 않음)."""
        try:
            return self.run(cmd, READ_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            return subprocess.CompletedProcess(cmd, -1, "", f"{READ_TIMEOUT_S}초 안에 답이 없습니다")
        except OSError as e:
            return subprocess.CompletedProcess(cmd, -1, "", str(e))

    # ---- 상태 ----

    def read_state(self, env: Mapping[str, str]) -> OpsState:
        fleet_probe = Probe(self.repo, self.run, self.proc_root)
        try:
            procs: list[Proc] | None = fleet_probe.procs()
            panes: dict[int, str] | None = fleet_probe.pane_sessions()
        except CheckError:
            procs = panes = None
        ds_addr = env.get("FLEET_DS") or default_server(self.repo)
        return OpsState(
            db=self._db(),
            bridge=self._bridge(procs, panes),
            fleet=self._fleet(fleet_probe, procs, panes),
            ds_addr=ds_addr,
            ds_ok=self.tcp_ok(ds_addr, TCP_TIMEOUT_S) if ds_addr else None,
            read_at=self.clock())

    def _db(self) -> DbState:
        r = self._read([*self.compose, "ps", "--all", "--format", "json"])
        if r.returncode != 0:
            return DbState(Health.UNKNOWN, None)
        try:
            text = r.stdout.strip()
            rows = json.loads(text) if text.startswith("[") else [json.loads(x) for x in text.splitlines() if x.strip()]
        except ValueError:
            return DbState(Health.UNKNOWN, None)
        if not all(isinstance(x, dict) for x in rows):
            return DbState(Health.UNKNOWN, None)
        names = {x.get("Name") for x in rows}
        running = any(x.get("Service") == "pg" and x.get("State") == "running" for x in rows)
        v = self._read(["docker", "ps", "-a", "--filter", f"volume={DB_VOLUME}", "--format", "{{.Names}}"])
        if v.returncode != 0:
            return DbState(Health.UNKNOWN, None)
        others = tuple(n for n in v.stdout.split() if n not in names)
        if not running:
            return DbState(Health.STOPPED, None, others)
        ready = self._read([*self.compose, "exec", "-T", "pg", "pg_isready", "-U", "postgres"])
        return DbState(Health.RUNNING, ready.returncode == 0, others)

    def _bridge(self, procs: list[Proc] | None, panes: dict[int, str] | None) -> BridgeState:
        r = self._read(["docker", "inspect", "-f",
                        "{{.State.Status}}|{{range .Config.Env}}{{println .}}{{end}}", BRIDGE_CONTAINER])
        net = None
        if r.returncode == 0:
            status, _, envs = r.stdout.partition("|")
            container = Health.RUNNING if status.strip() == "running" else Health.STOPPED
            for line in envs.splitlines():
                if line.startswith("IPONIC_NET="):
                    net = line.partition("=")[2] or None
        elif NO_OBJECT in r.stderr.lower():
            container = Health.STOPPED
        else:
            container = Health.UNKNOWN

        external: list[str] = []
        if procs is not None and panes is not None:
            for p in procs:
                if not is_bridge_argv(p.argv):
                    continue
                owner = owner_session(p.pid, procs, panes)
                if owner:
                    external.append(owner)
                elif container is Health.STOPPED:
                    # 컨테이너 안 프로세스도 호스트 /proc에 보이므로, 컨테이너가 없을 때만 외부로 셈
                    external.append(f"프로세스 {p.pid}")

        if container is Health.UNKNOWN or procs is None or panes is None:
            health = Health.UNKNOWN
        elif container is Health.RUNNING:
            health = Health.RUNNING
        elif external:
            health = Health.EXTERNAL
        else:
            health = Health.STOPPED

        try:
            port_busy: bool | None = Probe(self.repo, self.run, self.proc_root).port_busy(BRIDGE_PORT)
        except (CheckError, subprocess.TimeoutExpired, OSError):
            port_busy = None
        snap = self.http_get(SNAPSHOT_URL, HTTP_TIMEOUT_S)
        ws = snap.get("work_state") if isinstance(snap, dict) else None
        return BridgeState(health, net, tuple(dict.fromkeys(external)), port_busy,
                           ws if isinstance(ws, dict) else None)

    def _fleet(self, fleet_probe: Probe, procs: list[Proc] | None,
               panes: dict[int, str] | None) -> FleetState:
        try:
            status = status_from(observe(fleet_probe), None, self.clock()).value
        except (CheckError, subprocess.TimeoutExpired, OSError):
            status = Health.UNKNOWN.value
        external: list[str] = []
        if procs is not None and panes is not None:
            for p in procs:
                if not is_exe(p.argv, FLEET_EXE):
                    continue
                owner = owner_session(p.pid, procs, panes)
                if owner != SESSION:
                    external.append(owner or f"프로세스 {p.pid}")
        path = self.home / SETTINGS_REL
        last = load_settings(path, default_server(self.repo)) if path.is_file() else None
        return FleetState(status, tuple(dict.fromkeys(external)), last)

    def secrets_present(self) -> bool:
        return (self.repo / "design/db/secrets/postgres_password").is_file()

    # ---- 로그 ----

    def logs(self, target: str) -> str:
        """마지막 LOG_TAIL줄. 실패하면 "로그를 읽지 못했습니다(…)" 한 줄(예외를 내지 않음)."""
        cmds = {
            "db": [*self.compose, "logs", "--tail", str(LOG_TAIL), "pg"],
            # docker logs는 컨테이너 표준 오류를 표준 오류로 내므로 합쳐 순서를 지킨다
            "bridge": ["bash", "-c", f"docker logs --tail {LOG_TAIL} {BRIDGE_CONTAINER} 2>&1"],
            "fleet": ["tmux", "capture-pane", "-p", "-t", f"={SESSION}", "-S", f"-{LOG_TAIL}"],
        }
        if target not in cmds:
            return f"로그를 읽지 못했습니다(모르는 대상 {target})"
        r = self._read(cmds[target])
        if r.returncode != 0:
            return f"로그를 읽지 못했습니다({_reason(r)})"
        return r.stdout

    # ---- 실행 ----

    def _command(self, a: Action) -> tuple[list[str], float] | None:
        if a.target == "db" and a.verb == "start":
            return [*self.compose, "up", "-d"], DB_TIMEOUT_S
        if a.target == "db" and a.verb == "stop":
            return [*self.compose, "stop"], DB_TIMEOUT_S   # down · down -v는 쓰지 않음(설계 2장)
        if a.target == "bridge" and a.verb == "start" and a.net in ("local", "real"):
            cmd = [self.script, a.net, "up", "-d"]
            if a.net == "real":
                cmd.append("--confirmed-real")
            return cmd, BRIDGE_TIMEOUT_S
        if a.target == "bridge" and a.verb == "stop":
            return [self.script, "down"], BRIDGE_TIMEOUT_S
        return None

    def run_action(self, a: Action, env: Mapping[str, str]) -> tuple[bool, str]:
        """(성공, 마지막 출력 20줄). env는 그대로 넘긴다(값을 더하거나 빼지 않음)."""
        if a.target == "bridge" and a.verb == "start" and a.net == "real" and not a.confirmed:
            return False, REAL_UNCONFIRMED
        found = self._command(a)
        if found is None:
            return False, "허용되지 않은 조작입니다"
        cmd, timeout = found
        try:
            r = self.exec_cmd(cmd, timeout, env)
        except subprocess.TimeoutExpired:
            return False, f"{int(timeout)}초 안에 끝나지 않았습니다"
        except OSError as e:
            return False, f"실행하지 못했습니다({e})"
        return r.returncode == 0, _tail(r.stdout + r.stderr, DETAIL_LINES)
